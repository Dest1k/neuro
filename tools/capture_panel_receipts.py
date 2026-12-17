#!/usr/bin/env python3
"""Capture one single-GPU Pearl loopback trial under the owner's GPU lease.

No public shares or personal profiles. Use a fresh directory per sample.
Keep receipt_ns.json alongside manifest.json. The latter remains readable by
older tools. A local receipt counts only after independent verification.
Group official samples by trial.json run_mode, transport, physical GPU and executable.
The controlled mode is an isolated rate trial, never a production controller.
"""
import argparse
import base64
from contextlib import ExitStack, nullcontext
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_panel_rate import _control, _full_grant, _heartbeat, steady_work
    from test_miner_loopback import HEADER, require
else:
    from .bench_panel_rate import _control, _full_grant, _heartbeat, steady_work
    from .test_miner_loopback import HEADER, require

JOB = dict(job_id="offline", header=HEADER, target=f"{1 << 210:064x}", cert_version=3)
WALLET = "loopback-neuro-worker"
MAX_FRAME = 4 << 20
MAX_RAW = 3_000_000


def decode(token, *, compact=False):
    payload = base64.b64decode(token, validate=True)
    if payload.startswith(b"\x1f\x8b"):
        decoder = zlib.decompressobj(31)
        raw = decoder.decompress(payload, MAX_RAW + 1)
        require(decoder.eof and not decoder.unused_data, "bad gzip proof")
    else:
        raw = payload
        payload = gzip.compress(raw, 1, mtime=0)
    require(40 < len(raw) <= MAX_RAW, "invalid proof size")
    if compact:
        require(raw[:40] == struct.pack("<5Q", 1536, 5120, 4096, 128, 32),
                "expected a compact NEURO proof")
    return payload, len(raw), hashlib.sha256(raw).hexdigest()


def _header(value):
    require(isinstance(value, str) and len(value) == 152 and len(bytes.fromhex(value)) == 76,
            "expected a 76-byte header")
    return value.lower()


def capture(sock, seconds, folder, *, drain=False, compact=False, header=HEADER, on_authorized=None):
    job = dict(JOB, header=_header(header))

    def send(**fields):
        sock.sendall((json.dumps(dict(jsonrpc="2.0", **fields)) + "\n").encode())

    sock.settimeout(7)
    with sock.makefile("rb") as stream:
        first = json.loads(stream.readline(5000))
        require(first["method"] == "mining.authorize" and first["params"]["wallet"].startswith(WALLET),
                "unexpected local miner")
    send(id=first["id"], result=True, type="v2", error=None)
    if on_authorized is not None:
        on_authorized()
    send(method="mining.notify", params=job)
    start_ns = time.perf_counter_ns()
    window_ns = int(seconds * 1_000_000_000)
    end_ns = start_ns + window_ns + (7_000_000_000 if drain else 0)
    receipt_ns = []
    pending = bytearray()
    ids, digests, rows = set(), set(), []
    sock.settimeout(.18)
    while time.perf_counter_ns() < end_ns:
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        # A complete line arrives with the recv containing its newline. Frames
        # in one read share this timestamp even if writing the first is slow.
        elapsed_ns = time.perf_counter_ns() - start_ns
        if not chunk and elapsed_ns >= window_ns:
            break
        require(chunk, "miner disconnected early")
        pending.extend(chunk)
        require(len(pending) <= MAX_FRAME, "oversize frame")
        while b"\n" in pending:
            line, _, pending = pending.partition(b"\n")
            frame = json.loads(line)
            request = frame["id"]
            require(frame.get("method") == "mining.submit" and request not in ids and
                    frame["params"]["job_id"] == JOB["job_id"], "invalid submission")
            require(len(ids) < 512, "frame limit reached")
            ids.add(request)
            if 0 <= elapsed_ns < window_ns:
                require(len(rows) < 384, "receipt limit reached")
                payload, length, digest = decode(frame["params"]["plain_proof"], compact=compact)
                require(digest not in digests, "repeated proof")
                digests.add(digest)
                with (folder / f"p{len(rows):03d}.gz").open("xb") as out:
                    out.write(payload)
                receipt_ns.append(elapsed_ns)
                rows.append([round(elapsed_ns / 1_000_000_000, 4), digest, length])
            send(id=request, result=True, error=None)
    timing = dict(schema="pearl-panel-v2", start_ns=start_ns, window_ns=window_ns, receipt_ns=receipt_ns,
                  acknowledged_frames=len(ids),
                  raw_sha256=[row[1] for row in rows], header=job["header"],
                  cert_version=job["cert_version"], target=job["target"])
    with (folder / "receipt_ns.json").open("x", encoding="ascii") as out:
        json.dump(timing, out)
    return rows


def validate_mode(mode, batch, compact, *, controlled=False, progress=False, device=0, srb_id=None,
                  attempt_timing=False, pipe=False):
    require(mode in ("n", "s"), "unknown engine")
    require(all(type(x) is bool for x in (batch, compact, controlled, progress, attempt_timing, pipe)),
            "invalid mode flag")
    require(not pipe or controlled, "--pipe requires --controlled")
    require(not attempt_timing or controlled, "--attempt-timing requires --controlled")
    require(type(device) is int and device >= 0, "invalid GPU index")
    require(srb_id is None or mode == "s" and type(srb_id) is int and srb_id >= 0,
            "--srb-id requires one nonnegative SRB device ID")
    require(mode == "n" or not progress, "--progress is only available for NEURO")
    require(not batch or mode == "n", "--batch is only available for NEURO")
    require(not controlled or mode == "n" and compact and not batch,
            "--controlled requires NEURO --compact without --batch")
    require(not compact or batch or controlled, "--compact requires NEURO --batch or --controlled")


def command(mode, exe, port, work, batch=False, compact=False, *, controlled=False, progress=False,
            srb_id=None, attempt_timing=False, pipe=False):
    validate_mode(mode, batch, compact, controlled=controlled, progress=progress, srb_id=srb_id,
                  attempt_timing=attempt_timing, pipe=pipe)
    if mode == "s":
        args = [exe, "--disable-cpu", "--algorithm", "pearl", "--gpu-intensity", "31",
                "--pool", f"127.0.0.1:{port}", "--wallet", WALLET,
                "--disable-worker-watchdog", "--log-file", str(work / "bench.log")]
        if srb_id is not None:
            args.extend(["--gpu-id", str(srb_id)])
        return args
    config = dict(pool_host="127.0.0.1", pool_port=port, tls=False, wallet=WALLET,
                  worker="fixture", backend="cuda", rows=1024, cols=1024,
                  device=0, journal="probe.ledger")
    (work / "profile.json").write_text(json.dumps(config), encoding="ascii")
    args = [exe, "--config", "profile.json", "--compact" if compact else "--wide"]
    if batch:
        args.append("--batch")
    if progress or controlled:
        args.append("--progress")
    if controlled:
        args.extend(["--inference-pipe"] if pipe else ["--inference-state", "rate.state"])
        args.append("--drain-events")
    if attempt_timing:
        args.append("--attempt-timing")
    return args


def physical_gpu(device):
    """Resolve the physical NVML index, independent of CUDA enumeration order."""
    inventory = subprocess.run(
        ["nvidia-smi", "--query-gpu=index,uuid,pci.bus_id,driver_version",
         "--format=csv,noheader,nounits"], stdin=subprocess.DEVNULL, capture_output=True,
        check=True, timeout=8, text=True, encoding="ascii").stdout.splitlines()
    cards = {}
    for line in inventory:
        index, uuid, pci, driver = (v.strip() for v in line.split(","))
        require(index.isdecimal() and int(index) not in cards
                and re.fullmatch(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", uuid)
                and re.fullmatch(r"[0-9a-fA-F]{4,8}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", pci)
                and re.fullmatch(r"\d+(?:\.\d+)+", driver), "invalid GPU inventory")
        cards[int(index)] = dict(index=int(index), uuid=uuid, pci_bus_id=pci, driver_version=driver)
    require(device in cards, "missing physical GPU")
    return cards[device]


def srb_device(exe, work, gpu, expected):
    """SRB numbers all backends together. CUDA ordinal 0 can be SRB GPU1."""
    inventory = subprocess.run(
        [exe, "--list-devices"], cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, check=True, timeout=15).stdout.decode("ascii", errors="replace")
    inventory = re.sub(r"\x1b\[[0-9;]*m", "", inventory)
    domain, address = gpu["pci_bus_id"].lower().split(":", 1)
    devices = re.findall(r"^\s*GPU(\d+)\s+\[CUDA\]\[\d+\]\s+"
                         r"\[([a-f0-9]{4,8}):([a-f0-9]{2}:[a-f0-9]{2}\.[0-7])\]\s*:",
                         inventory, re.MULTILINE | re.IGNORECASE)
    ids = [int(i) for i, d, a in devices if int(d, 16) == int(domain, 16) and a.lower() == address]
    require(len(ids) == 1 and (expected is None or ids[0] == expected),
            "cannot uniquely match SRB CUDA ID to physical PCI address")
    return ids[0]


def progress_bytes(output, seconds, compact, controlled, receipts, *, attempt_timing=False, pipe_sequence=None):
    """Audit the worker stdout. Receipts include all ACKs in the shutdown tail."""
    validate_mode("n", compact and not controlled, compact, controlled=controlled,
                  attempt_timing=attempt_timing, pipe=pipe_sequence is not None)
    require(pipe_sequence is None or type(pipe_sequence) is int and 2 <= pipe_sequence < 2**63,
            "invalid pipe sequence")
    require(type(output) is bytes and 0 < len(output) <= 4 * 1024**2, "invalid worker output size")
    require(type(seconds) is int and 20 <= seconds <= 117 and type(receipts) is int and 0 <= receipts <= 512,
            "invalid capture duration or ACK count")
    counts = [int(x) for x in re.findall(rb"\d+", output.splitlines()[-1])]
    rows, cols = (1536, 5120) if compact else (1024, 8192)
    require(len(counts) == 9 and counts[0] == 1 and counts[1] > 0
            and counts[2] == counts[1] * rows * cols // 128
            and counts[3] == counts[4] == counts[5] == receipts and not any(counts[6:]),
            "inconsistent final worker counters")
    # This includes the process tail. It is not the receipt interval.
    sample = steady_work(output, seconds + 3, 0, rows, cols, counts[2], controlled=controlled,
                         pipe_sequence=pipe_sequence)
    require(sample["attempts"] > 0, "no completed work")
    if controlled:
        resume = next(line.split() for line in output.splitlines() if line.startswith(b"NRESUME1"))
        require(resume[1].isdigit() and 0 < int(resume[1]) < 2**63, "invalid grant sequence")
    else:
        require(not any(line.startswith((b"NDRAIN", b"NRESUME")) for line in output.splitlines()),
                "unexpected control records")
    info = dict(counters=counts, process_progress=sample, stdout_sha256=hashlib.sha256(output).hexdigest())
    if attempt_timing:
        if __package__:
            from .attempt_profile import timings
        else:
            from attempt_profile import timings
        profile = timings(output, counts[1])
        hits = sum(g["count"] for g in profile["groups"] if g["hit"])
        require(0 <= receipts - hits <= profile["warmup_attempts"], "impossible measured hit count")
        info["attempt_profile"] = profile
    else:
        require(not any(line.startswith(b"NSTEP") for line in output.splitlines()), "unexpected timing data")
    return info


def trial(mode, exe, seconds, folder, batch=False, compact=False, *, header=HEADER,
          controlled=False, progress=False, device=0, srb_id=None, expected_sha256=None,
          attempt_timing=False, pipe=False):
    header = _header(header)
    validate_mode(mode, batch, compact, controlled=controlled, progress=progress, device=device,
                  srb_id=srb_id, attempt_timing=attempt_timing, pipe=pipe)
    progress = progress or controlled
    # NEURO counts startup and shutdown against its 120 s process timer.
    require(type(seconds) is int and 20 <= seconds <= 120 and (mode != "n" or seconds <= 117),
            "timed NEURO captures allow 20..117 s plus 3 s for startup and shutdown")
    exe = Path(exe).resolve(strict=True)
    with exe.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    require(expected_sha256 is None or digest == expected_sha256.lower(), "unexpected miner executable")
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(seconds + 3))
    gpu = physical_gpu(device)
    if mode == "n":
        # Pin logical CUDA device 0 by UUID in the child only. Do not silently
        # override an existing visibility restriction with a different GPU.
        require(env.get("CUDA_VISIBLE_DEVICES", gpu["uuid"]) == gpu["uuid"], "conflicting CUDA mask")
        env["CUDA_VISIBLE_DEVICES"] = gpu["uuid"]
    folder.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="neuro-trial-") as root, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        work = Path(root)
        if mode == "s":
            srb_id = srb_device(exe, work, gpu, srb_id)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(30)
        args = command(mode, exe, listener.getsockname()[1], work, batch, compact,
                       controlled=controlled, progress=progress, srb_id=srb_id,
                       attempt_timing=attempt_timing, pipe=pipe)
        if compact:
            profile = (work / "profile.json").read_bytes()
        output = folder / "progress.log"
        status = None
        if pipe:
            control = _control().InferencePipe().owned()
        else:
            control = _full_grant(work / "rate.state") if controlled else nullcontext()
        with (output.open("xb") if progress else nullcontext(subprocess.DEVNULL)) as stdout, \
                control as writer, \
                subprocess.Popen(args, cwd=root, env=env, stdin=writer.reader if pipe else subprocess.DEVNULL,
                                 stdout=stdout, stderr=subprocess.DEVNULL) as proc:
            try:
                if pipe:
                    writer.child_started()
                with listener.accept()[0] as link, ExitStack() as stack:
                    def authorized():
                        # Do not queue grants during CUDA startup. Keep sending through clean exit.
                        nonlocal status
                        status = stack.enter_context(_heartbeat(writer, proc))

                    rows = capture(link, seconds, folder, drain=mode == "n",
                                   compact=compact, header=header, on_authorized=authorized if pipe else None)
                    if mode == "n":
                        # No receipt after the cutoff participates in the sample.
                        require(proc.wait(timeout=2) == 0, "miner did not exit cleanly")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
        if compact:
            journal = work / "probe.ledger.compact1536"
            require((work / "profile.json").read_bytes() == profile and not (work / "probe.ledger").exists()
                    and journal.is_file() and journal.stat().st_size > 0,
                    "expected an unchanged profile and separate compact journal")
    manifest = json.dumps([mode, seconds, rows]).encode("ascii")
    timing = (folder / "receipt_ns.json").read_bytes()
    info = dict(schema="pearl-panel-trial-v1", engine=mode, batch=batch, compact=compact,
                run_mode="srb" if mode == "s" else "controlled" if controlled else "standalone",
                progress=progress, attempt_timing=attempt_timing, gpu=gpu, srb_id=srb_id,
                executable_sha256=digest, seconds=seconds,
                manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                timing_sha256=hashlib.sha256(timing).hexdigest(),
                capture_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                argv=["bench.log" if a == str(work / "bench.log") else a for a in args[1:]])
    if pipe:
        require(status is not None, "missing pipe heartbeat")
        info.update(status, pipe=True, pipe_sequence=writer.sequence)
    if progress:
        require(output.stat().st_size <= 4 * 1024**2, "oversize worker output")
        info.update(progress_bytes(output.read_bytes(), seconds, compact, controlled,
                                   json.loads(timing)["acknowledged_frames"], attempt_timing=attempt_timing,
                                   pipe_sequence=info.get("pipe_sequence")))
    with (folder / "trial.json").open("x", encoding="ascii") as out:
        json.dump(info, out)
    with (folder / "manifest.json").open("xb") as out:
        out.write(manifest)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--engine", choices=("neuro", "srb"), required=True)
    parser.add_argument("--seconds", type=int, default=62)
    parser.add_argument("--header-hex", default=HEADER, type=_header, help="76-byte synthetic job header")
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--compact", action="store_true", help="NEURO 1536x5120 with --batch or --controlled")
    parser.add_argument("--device", type=int, default=0, help="physical nvidia-smi index (default 0)")
    parser.add_argument("--srb-id", type=int, help="also require this SRBMiner ID after matching by PCI")
    parser.add_argument("--progress", action="store_true", help="save NEURO progress.log and check counters")
    parser.add_argument("--controlled", action="store_true",
                        help="NEURO compact at constant full grant, implies --progress")
    parser.add_argument("--pipe", action="store_true", help="send --controlled NIF1 grants over stdin")
    parser.add_argument("--attempt-timing", action="store_true", help="profile controlled worker attempts")
    parser.add_argument("--capture-dir", required=True, type=Path)
    args = parser.parse_args()
    mode = "n" if args.engine == "neuro" else "s"
    try:
        validate_mode(mode, args.batch, args.compact, controlled=args.controlled,
                      progress=args.progress, device=args.device, srb_id=args.srb_id,
                      attempt_timing=args.attempt_timing, pipe=args.pipe)
    except ValueError as error:
        parser.error(str(error))
    count = trial(mode, args.miner, args.seconds, args.capture_dir, batch=args.batch,
                  compact=args.compact, header=args.header_hex, expected_sha256=args.sha256,
                  controlled=args.controlled, progress=args.progress, device=args.device, srb_id=args.srb_id,
                  attempt_timing=args.attempt_timing, pipe=args.pipe)
    print(json.dumps(dict(engine=args.engine, batch=args.batch, receipts=count, seconds=args.seconds,
                          executable_sha256=args.sha256.lower(), verified=False, pool_acceptance_checked=False,
                          controlled=args.controlled, device=args.device, progress=args.progress or args.controlled,
                          attempt_timing=args.attempt_timing, pipe=args.pipe,
                          **({"compact": True} if args.compact else {}))))


if __name__ == "__main__":
    main()
