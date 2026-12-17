#!/usr/bin/env python3
"""Offline CUDA contention probe. Run under the project's existing GPU lease.

Each phase repeats the same teacher-forced fp16 sequence for a fixed time.
TTFT includes prefill and first-token selection. ITL includes synchronized
single-token SDPA decode. Miner rates cover its entire local job, including
any idle gaps. Use --continuous to test without deliberate idle periods.
"""

import argparse
from contextlib import nullcontext
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

CLOCK = time.perf_counter
SEED = 173
LAYERS, HEADS, DIM, VOCAB = 8, 12, 64, 8192
WIDTH = HEADS * DIM
JOB = dict(job_id="bench-1024", cert_version=3, target=f"{1:064x}",
           header=bytes((11 + 7 * i) % 256 for i in range(76)).hex())


def distribution(values):
    if not values:
        raise RuntimeError("no completed inference steps")
    ordered = sorted(values)

    def percentile(q):
        pos = (len(ordered) - 1) * q / 100
        lo = int(pos)
        return ordered[lo] + (pos - lo) * (ordered[math.ceil(pos)] - ordered[lo])

    return dict(n=len(values), mean=sum(values) / len(values),
                **{f"p{q}": percentile(q) for q in (50, 95, 99)})


def build_step(torch, args):
    nn = torch.nn
    batch, length = args.batch, args.prompt + args.decode

    class Block(nn.Module):
        def __init__(self):
            super().__init__()
            self.norm = nn.LayerNorm(WIDTH)
            self.qkv = nn.Linear(WIDTH, WIDTH * 3, bias=False)
            self.out = nn.Linear(WIDTH, WIDTH, bias=False)
            self.ff = nn.Sequential(nn.LayerNorm(WIDTH), nn.Linear(WIDTH, WIDTH * 4),
                                    nn.GELU(), nn.Linear(WIDTH * 4, WIDTH))
            self.kv = torch.empty(2, batch, HEADS, length, DIM)

        def forward(self, x, offset):
            n = x.size(1)
            q, k, v = self.qkv(self.norm(x)).view(batch, n, 3, HEADS, DIM).unbind(2)
            end = offset + n
            keys, vals = self.kv.unbind(0)
            keys[:, :, offset:end].copy_(k.transpose(1, 2))
            vals[:, :, offset:end].copy_(v.transpose(1, 2))
            # Decode has just one query and all stored keys are already causal.
            attended = nn.functional.scaled_dot_product_attention(
                q.transpose(1, 2), keys[:, :, :end], vals[:, :, :end], is_causal=(offset == 0))
            x = x + self.out(attended.transpose(1, 2).reshape(batch, n, WIDTH))
            return x + self.ff(x)

    class Decoder(nn.Module):
        def __init__(self):
            super().__init__()
            self.tokens = nn.Embedding(VOCAB, WIDTH)
            self.positions = nn.Embedding(length, WIDTH)
            self.blocks = nn.ModuleList(Block() for _ in range(LAYERS))
            self.head = nn.Sequential(nn.LayerNorm(WIDTH), nn.Linear(WIDTH, VOCAB, bias=False))

        def forward(self, offset):
            end = args.prompt if offset == 0 else offset + 1
            x = self.tokens(ids[:, offset:end]) + self.positions(positions[offset:end])
            for layer in self.blocks:
                x = layer(x, offset)
            return self.head(x[:, -1]).argmax(-1)

    torch.manual_seed(SEED)
    device = torch.device("cuda", args.device)
    with torch.device(device):
        ids = torch.randint(VOCAB, (batch, length))
        positions = torch.arange(length)
        # Construct in fp16 including the persistent KV buffers.
        previous = torch.get_default_dtype()
        torch.set_default_dtype(torch.float16)
        try:
            model = Decoder().eval()
        finally:
            torch.set_default_dtype(previous)

    def step(offset):
        model(offset)
        torch.cuda.synchronize(device)

    return step


class Control:
    """One writer refreshes the state even during a long CUDA synchronization."""
    def __init__(self, path, policy, batch):
        self.path, self.policy, self.batch = path, policy, batch
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.done = False
        self.error = None
        self.stage = "startup"
        self.ttft = None
        self.itls = []
        self.rows = []
        self.thread = threading.Thread(target=self.run, daemon=True)

    def publish(self, stage, permille, release):
        if not 0 <= permille <= 1000:
            raise ValueError("invalid policy output")
        tmp = self.path.with_suffix(".tmp")
        generation = len(self.rows) + 1
        stamp = time.time_ns() // 1_000_000
        tmp.write_bytes(f"NIF1 {stamp} {generation} {int(permille)} {int(release)}\n".encode("ascii"))
        for retry in range(11):
            try:
                os.replace(tmp, self.path)
                break
            except PermissionError:  # overlapping Windows reader
                if retry == 10:
                    raise
                time.sleep(.002)
        self.rows.append((CLOCK(), stage, permille, release))

    def observe(self, stage, ttft=None, itl=None):
        with self.lock:
            if self.error:
                raise self.error
            if self.stage != stage:
                self.wake.set()
            self.stage = stage
            if ttft is not None:
                self.ttft = ttft
            if itl is not None:
                self.itls.append(itl)

    def run(self):
        try:
            while True:
                self.wake.wait(.05)
                with self.lock:
                    self.wake.clear()
                    if self.done:
                        return
                    stage, ttft = self.stage, self.ttft
                    itl = sum(self.itls) / len(self.itls) if self.itls else None
                    self.ttft = None
                    self.itls.clear()
                if stage == "startup":
                    self.publish(stage, 0, False)
                    continue
                prefill, decoding = stage == "prefill", stage == "decode"
                action = self.policy.update(now=CLOCK(), running=self.batch if prefill or decoding else 0,
                                            waiting=0, ttft_ms=ttft, itl_ms=itl,
                                            prefill=prefill, decoding=decoding, kv_fraction=None,
                                            payload_ready=decoding)
                self.publish(stage, action.permille, action.release)
        except Exception as exc:
            self.error = exc

    def __enter__(self):
        self.publish("startup", 0, False)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.done = True
        self.wake.set()
        self.thread.join(timeout=1)
        self.ended = CLOCK()
        if self.thread.is_alive():
            raise TimeoutError("state writer did not exit")
        if self.error:
            raise self.error

    def report(self):
        intervals = [(b[0] - a[0], *a[1:]) for a, b in zip(self.rows, self.rows[1:])]
        last = self.rows[-1]
        intervals.append((self.ended - last[0], *last[1:]))
        gap = max(dt for dt, *_ in intervals)
        stages = {}
        for stage in ("prefill", "decode", "idle"):
            rows = [(dt, p, release) for dt, s, p, release in intervals if s == stage]
            duration = sum(dt for dt, *_ in rows)
            stages[stage] = dict(seconds=duration, updates=len(rows),
                                 mean_permille=sum(dt * p for dt, p, _ in rows) / duration if duration else None,
                                 release_seconds=sum(dt for dt, _, r in rows if r))
        return dict(writes=len(self.rows), max_gap_ms=gap * 1000, ttl_exceeded=gap >= .35,
                    requested=stages)


def measure(args, torch, step, end, proc=None, control=None):
    cuda = torch.cuda
    cuda.reset_peak_memory_stats()
    free, total = cuda.mem_get_info()
    min_free = free
    ttft, itl = [], []
    idle = 0.
    started = CLOCK()
    wall_start = time.time_ns() // 1_000_000
    while CLOCK() < end and (proc is None or proc.poll() is None):
        if control:
            control.observe("prefill")
        before = CLOCK()
        step(0)
        prev = CLOCK()
        ttft.append((prev - before) * 1000)
        if control:
            control.observe("decode", ttft=ttft[-1])
        for offset in range(args.prompt, args.prompt + args.decode):
            if prev >= end:
                break
            step(offset)
            now = CLOCK()
            itl.append((now - prev) * 1000)
            prev = now
            if control:
                control.observe("decode", itl=itl[-1])
        min_free = min(min_free, cuda.mem_get_info()[0])
        if args.gap_ms and len(ttft) % 3 == 0 and prev < end:
            if control:
                control.observe("idle")
            before = CLOCK()
            time.sleep(max(0., min(end - before, args.gap_ms * .001)))
            idle += CLOCK() - before
    elapsed = CLOCK() - started
    if elapsed < args.seconds - .6:
        raise RuntimeError("miner exited before completion of the measurement window")
    mib = 1024 ** 2
    return dict(start_epoch_ms=wall_start, seconds=elapsed, idle_seconds=idle,
                ttft_ms=distribution(ttft), itl_ms=distribution(itl),
                prefill_tok_s=args.batch * args.prompt * len(ttft) * 1000 / sum(ttft),
                decode_tok_s=args.batch * len(itl) * 1000 / sum(itl),
                output_tok_s_wall=args.batch * (len(ttft) + len(itl)) / elapsed,
                vram_mib=dict(torch_peak_allocated=cuda.max_memory_allocated() / mib,
                              torch_peak_reserved=cuda.max_memory_reserved() / mib,
                              device_total=total / mib, min_free_sampled=min_free / mib))


def notify(listener, proc, wallet, deadline):
    while proc.poll() is None and CLOCK() < deadline:
        listener.settimeout(.1)
        try:
            conn, _ = listener.accept()
            break
        except socket.timeout:
            continue
    else:
        raise RuntimeError(f"miner did not connect (exit {proc.poll()})")
    listener.close()
    try:
        conn.settimeout(max(.01, deadline - CLOCK()))
        with conn.makefile("rb") as stream:
            frame = json.loads(stream.readline(8192))
        if (frame.get("jsonrpc") != "2.0" or frame.get("method") != "mining.authorize"
                or frame["params"].get("wallet") != wallet or frame["params"].get("type") != "v2"):
            raise ValueError("unexpected loopback authorization")
        for payload in (dict(id=frame["id"], result=True, type="v2", error=None),
                        dict(method="mining.notify", params=JOB)):
            conn.sendall((json.dumps(dict(jsonrpc="2.0", **payload)) + "\n").encode())
        return conn
    except BaseException:
        conn.close()
        raise


def miner_report(output, elapsed, cols=1024, rows=1024):
    lines = output.strip().splitlines()
    fields = [int(x) for x in re.findall(rb"\d+", lines[-1])] if lines else []
    if len(fields) != 9 or fields[0] != 1 or any(fields[3:]) or fields[2] != fields[1] * rows * cols // 128:
        raise RuntimeError("missing final counters, unexpected share or incorrect CUDA tile count")
    _, attempts, tiles = fields[:3]
    samples = []
    for line in lines:
        match = re.search(rb"(\d+:\d+:\d+).*?(\d+\.\d+) TH/s", line)
        if match:
            samples.append(dict(clock=match[1].decode("ascii"), th_s=float(match[2])))
    return dict(job_seconds=elapsed, attempts=attempts, attempts_s=attempts / elapsed,
                checked_tiles=tiles, th_s=tiles * 8 * 16 * 4096 / 1e12 / elapsed,
                rolling_samples=samples)


def alongside(args, torch, step, policy, deadline, *, compact=False):
    if compact and (policy is None or args.cols != 1024):
        raise ValueError("compact requires a controlled 1024 square profile")
    with tempfile.TemporaryDirectory(prefix="neuro-bench-") as directory, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        work = Path(directory)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        wallet = "fixture-" + secrets.token_hex(8)
        profile = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1], tls=False,
                       wallet=wallet, worker="loopback", backend="cuda", device=args.device,
                       rows=1024, cols=args.cols, journal="test.ledger")
        (work / "test.json").write_text(json.dumps(profile), encoding="ascii")
        cmd = [args.miner, "--config", "test.json"]
        if compact:
            cmd.append("--compact")
        state = work / "state.txt"
        if policy is not None:
            cmd += ["--inference-state", state.name]
        env = dict(os.environ, NEURO_WALLET=wallet, NEURO_MAX_ATTEMPTS="",
                   NEURO_MAX_SECONDS=str(args.seconds))
        if CLOCK() + args.seconds + 4 > deadline:
            raise TimeoutError("insufficient time for complete miner run")
        controller = Control(state, policy, args.batch) if policy is not None else nullcontext()
        # A Windows pipe could fill before the inference loop has finished.
        with (work / "console.log").open("w+b") as log, controller as control:
            started = CLOCK()
            proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT)
            limit = started + args.seconds + 4
            watchdog = threading.Timer(max(0., limit - CLOCK()), proc.kill)
            watchdog.daemon = True
            try:
                watchdog.start()
                with notify(listener, proc, wallet, started + 3):
                    sent = CLOCK()
                    result = measure(args, torch, step, sent + args.seconds, proc, control)
                    proc.wait(timeout=max(.01, limit - CLOCK()))
                    ended = CLOCK()
                if proc.returncode:
                    raise RuntimeError(f"miner failed (exit {proc.returncode})")
                log.seek(0)
                output = log.read(65536)
            finally:
                watchdog.cancel()
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
        rows, cols = (1536, 5120) if compact else (1024, args.cols)
        result["miner"] = miner_report(output, ended - sent, rows=rows, cols=cols)
        result["miner"]["startup_seconds"] = sent - started
        if control:
            result["control"] = control.report()
        elif not result["miner"]["attempts"]:
            raise RuntimeError("unrestricted miner made no progress")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", type=Path, help="CUDA miner executable, enables both paired tests")
    parser.add_argument("--protected-first", action="store_true", help="run controlled miner before unthrottled")
    parser.add_argument("--repeat-baseline", action="store_true", help="sample thermal drift after paired phases")
    parser.add_argument("--cols", type=int, choices=(1024, 2048, 4096, 8192, 16384), default=1024)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--output", type=Path, help="also save JSON report to this new file")
    parser.add_argument("--seconds", type=int, default=12, help="per phase, 4..22")
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--prompt", type=int, default=1024)
    parser.add_argument("--decode", type=int, default=256, help="decode steps after first token")
    parser.add_argument("--ttft-ms", type=float, help="policy threshold, default baseline p95 + 2%%")
    parser.add_argument("--itl-ms", type=float, help="policy threshold, default baseline mean + 2%%")
    gap = parser.add_mutually_exclusive_group()
    gap.add_argument("--gap-ms", type=int, default=800, help="idle after every third sequence")
    gap.add_argument("--continuous", dest="gap_ms", action="store_const", const=0)
    args = parser.parse_args()
    if args.cols in (8192, 16384) and not args.miner:
        parser.error("experimental panel widths require --miner")
    if not (4 <= args.seconds <= 22 and 1 <= args.batch <= 4 and 16 <= args.prompt <= 2048
            and 1 <= args.decode <= 2048 and args.device >= 0 and 0 <= args.gap_ms <= 2000):
        parser.error("use 4..22 s, batch 1..4, prompt 16..2048, decode 1..2048, gap 0..2000 ms, device >= 0")
    for value in (args.ttft_ms, args.itl_ms):
        if value is not None and not 0 < value < math.inf:
            parser.error("latency thresholds must be positive finite numbers")
    if args.repeat_baseline and (not args.miner or args.seconds > 17):
        parser.error("repeated baseline needs --miner and at most 17 s")
    if args.output and args.output.exists():
        parser.error("output already exists")
    if args.miner:
        args.miner = args.miner.resolve(strict=True)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from inference_control import Policy

    deadline = CLOCK() + 96
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA PyTorch is required")
    torch.cuda.set_device(args.device)
    report = dict(gpu=torch.cuda.get_device_name(), device=args.device,
                  torch=torch.__version__, cuda=torch.version.cuda,
                  workload=dict(seed=SEED, fp16=True, sdpa=True, layers=LAYERS, width=WIDTH,
                                heads=HEADS, batch=args.batch, prompt=args.prompt, decode=args.decode,
                                gap_ms_every_three=args.gap_ms, seconds_per_phase=args.seconds,
                                miner_cols=args.cols if args.miner else None))

    with torch.inference_mode():
        step = build_step(torch, args)
        for _ in range(2):
            step(0)
            for offset in range(args.prompt, args.prompt + min(args.decode, 32)):
                step(offset)
        if CLOCK() + args.seconds > deadline:
            raise TimeoutError("warmup exceeded time budget")
        baseline = report["baseline"] = measure(args, torch, step, CLOCK() + args.seconds)
        if args.miner:
            limits = dict(ttft_ms=args.ttft_ms or baseline["ttft_ms"]["p95"] * 1.02,
                          itl_ms=args.itl_ms or baseline["itl_ms"]["mean"] * 1.02)
            report["policy_limits"] = limits
            modes = ("adaptive", "competitive") if args.protected_first else ("competitive", "adaptive")
            for mode in modes:
                policy = Policy(**limits) if mode == "adaptive" else None
                report[mode] = alongside(args, torch, step, policy, deadline)
            if args.repeat_baseline:
                if CLOCK() + args.seconds > deadline:
                    raise TimeoutError("insufficient time for final baseline")
                report["baseline_after"] = measure(args, torch, step, CLOCK() + args.seconds)
            for mode in ("competitive", "adaptive"):
                trial = report[mode]
                trial["vs_baseline"] = dict(
                    ttft_p95_ratio=trial["ttft_ms"]["p95"] / baseline["ttft_ms"]["p95"],
                    itl_p95_ratio=trial["itl_ms"]["p95"] / baseline["itl_ms"]["p95"],
                    decode_rate_ratio=trial["decode_tok_s"] / baseline["decode_tok_s"],
                    prefill_rate_ratio=trial["prefill_tok_s"] / baseline["prefill_tok_s"])
            report["miner_rate_ratio"] = (report["adaptive"]["miner"]["th_s"] /
                                          report["competitive"]["miner"]["th_s"])
    data = json.dumps(report, indent=2, allow_nan=False)
    print(data)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(data + "\n")


if __name__ == "__main__":
    main()
