#!/usr/bin/env python3
"""Single leased GPU, local v3 job, synthetic arrivals, no model or pool.

This measures the callback boundary of a real controlled compact worker.
Use a fresh private output directory. No proof rate or TP4 inference claim.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

if __package__:
    from .bench_inference import miner_report, notify
    from .fleet_drain import _records
    from .fleet_qualification import _distribution
    from .inference_control import InferencePipe, Policy, RequestGate, Writer
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_inference import miner_report, notify
    from fleet_drain import _records
    from fleet_qualification import _distribution
    from inference_control import InferencePipe, Policy, RequestGate, Writer


class _Recording:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.frames = {}
        self.failures = []

    @contextmanager
    def prepare(self, action):
        start = time.perf_counter_ns()
        with super().prepare(action) as commit:
            def publish(retries):
                try:
                    seq = commit(retries)
                except OSError as exc:
                    self.failures.append(dict(permille=action.permille,
                                              code=getattr(exc, "winerror", exc.errno)))
                    raise
                self.frames[seq] = (start, time.perf_counter_ns(), action.permille)
                return seq
            yield publish


class Recorder(_Recording, Writer):
    pass


class PipeRecorder(_Recording, InferencePipe):
    pass


def require(cond, message=None):
    if not cond:
        raise ValueError(message or "incomplete or inconsistent worker evidence")


def summary(log, frames, requests):
    return summary_from_events(_records(log, frames), frames, requests)


def summary_from_events(events, frames, requests):
    """Use already validated worker events from the same capture as the counters."""
    times = {key: [] for key in ("publish", "hold_seen", "work_tail", "drain", "idle_return",
                                  "grant_to_done")}
    require(requests)
    for i, (entry, seq, end) in enumerate(requests):
        # A heartbeat acknowledging a later hold cannot replace the request ACK.
        require(seq in frames and seq in events)
        start, published, duty = frames[seq]
        seen, admitted, submit, done, ack = events[seq]
        require(entry <= start <= published < end and duty == 0 and admitted > 0
                and ack <= end and done >= entry - 350_000_000)
        limit = requests[i + 1][1] if i + 1 < len(requests) else max(frames) + 1
        progress = [s for s in frames if seq < s < limit and frames[s][2] > 0]
        require(progress and frames[progress[0]][0] >= end)
        first = next((s for s in progress if s in events), None)
        require(first is not None)
        completed, resumed, previous = events[first]
        require(previous == done and ack <= resumed and completed > resumed)
        if i + 1 < len(requests):
            require(completed < requests[i + 1][0])
        for s in events:
            if seq < s < first and frames[s][2] == 0:
                require(events[s][1:4] == [admitted, submit, done])
        for k, ns in zip(times, (published - entry, seen - entry, max(0, done - entry), ack - entry,
                                 completed - end, completed - frames[progress[0]][0])):
            times[k].append(ns / 1e6)
    return {f"{k}_ms": _distribution(v) for k, v in times.items()}


def plain_summary(log, frames, requests):
    """Observe plateaus through NPROG1 only. No observation here can certify drain."""
    samples = []
    for line in log.read_bytes().splitlines():
        require(not line.startswith((b"NDRAIN", b"NRESUME")))
        if not line.startswith(b"NPROG"):
            continue
        fields = line.split()
        require(len(fields) == 4 and fields[0] == b"NPROG1")
        stamp, tiles, duty = map(int, fields[1:])
        require(stamp > 0 and tiles >= 0 and tiles % 61440 == 0 and -1 <= duty <= 1000)
        if samples:
            require(stamp > samples[-1][0] and tiles >= samples[-1][1])
        samples.append((stamp, tiles, duty))
    require(samples and requests)
    cycles = []
    previous = 0
    for i, (entry, seq, end) in enumerate(requests):
        start, published, duty = frames[seq]
        require(entry <= start <= published < end and duty == 0)
        limit = requests[i + 1][0] if i + 1 < len(requests) else samples[-1][0] + 1
        require(end < limit)
        grants = [t for t, _, value in frames.values() if entry <= t < limit and value > 0]
        require(grants and min(grants) >= end)
        hold = [(tiles, rate) for t, tiles, rate in samples if entry + 25_000_000 <= t < end]
        require(len(hold) >= 2 and len(set(hold)) == 1 and hold[0][1] == 0)
        tiles = hold[0][0]
        require(tiles > previous)
        resumed = [v for t, v, rate in samples if min(grants) <= t < limit and rate > 0 and v > tiles]
        require(resumed)
        cycles.append(dict(samples=len(hold), held_tiles=tiles, first_resumed_tiles=resumed[0]))
        previous = tiles
    return dict(observed_plateaus=cycles, drain_ok=None)


def run(exe, device, cycles, output, *, plain=False, pipe=False):
    if plain and pipe:
        raise ValueError("pipe requires drain events")
    require(1 <= cycles <= 64 and 0 <= device <= 31)
    exe = exe.resolve(strict=True)
    output.mkdir(mode=0o700)
    log = output / "output"
    requests = []
    data = dict(cycles=cycles, device=device, exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                synthetic_arrivals=True, target=1, requests=requests, pipe=pipe)
    data["drain_events"] = not plain
    with tempfile.TemporaryDirectory(prefix="neuro-revoke-") as work, socket.socket() as listener:
        root = Path(work)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        wallet = "fixture-" + secrets.token_hex(8)
        profile = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1],
                       tls=False, wallet=wallet, worker="test", device=device,
                       backend="cuda", rows=1024, cols=1024, journal="job.ledger")
        (root / "job.json").write_text(json.dumps(profile), encoding="ascii")
        control = ["--inference-pipe"] if pipe else ["--inference-state", "state"]
        cmd = [exe, "--config", "job.json", "--compact", "--progress", "--drain-events",
               *control, "--stop-file", "stop"]
        if plain:
            cmd.remove("--drain-events")
        env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(cycles + 25))
        writer = PipeRecorder() if pipe else Recorder(root / "state")
        data["frames"] = writer.frames
        data["commit_errors"] = writer.failures
        gate = RequestGate(writer, Policy())

        def idle():
            return SimpleNamespace(running=0, waiting=0, ttft_ms=None, itl_ms=None,
                                   prefill=False, decoding=False, kv_fraction=.3)

        def sample_for(duration):
            stop = time.monotonic() + duration
            while time.monotonic() < stop:
                if gate.failed or proc.poll() is not None:
                    raise RuntimeError(f"controller_failed={gate.failed}, exit={proc.poll()}, "
                                       f"last_errors={writer.failures[-2:]}")
                gate.observe(idle, raise_on_error=True)
                time.sleep(.045)

        start = time.perf_counter()
        try:
            with writer.owned(), log.open("xb") as out, subprocess.Popen(
                    cmd, cwd=root, env=env, stdin=writer.reader if pipe else subprocess.DEVNULL,
                    stdout=out, stderr=subprocess.STDOUT) as proc:
                try:
                    if pipe:
                        writer.child_started()
                    data["pid"] = proc.pid
                    with notify(listener, proc, wallet, start + 8):
                        sample_for(6)
                        for i in range(cycles):
                            ticket, = gate.arrive()
                            seq = writer.sequence
                            time.sleep(.150 if plain else .060)
                            require(gate.observe(idle).permille == 0)
                            time.sleep(.125 if plain else .045)
                            end = time.perf_counter_ns()
                            gate.end(ticket)
                            requests.append((ticket.request_in_ns, seq, end))
                            sample_for(.57 + .009 * (i % 5))
                        (root / "stop").touch()
                        require(proc.wait(timeout=5) == 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=4)
        finally:
            (output / "commands.json").write_text(json.dumps(data), encoding="ascii")
        require(not gate.failed and (root / "job.ledger.compact1536").stat().st_size)
        totals = miner_report(log.read_bytes(), time.perf_counter() - start, cols=5120, rows=1536)
        require(totals["attempts"] > 0 and len(requests) == cycles)
        analyze = plain_summary if plain else summary
        return dict(pid=data["pid"], exe_sha256=data["exe_sha256"], totals=totals,
                    commit_errors=writer.failures, pipe=pipe,
                    **analyze(log, writer.frames, requests))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--device", required=True, type=int)
    parser.add_argument("--cycles", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plain", action="store_true",
                      help="check sampled progress during holds with drain events disabled")
    mode.add_argument("--pipe", action="store_true", help="send sequenced NIF1 frames over stdin")
    args = parser.parse_args()
    result = run(args.miner, args.device, args.cycles, args.output, plain=args.plain, pipe=args.pipe)
    (args.output / "summary.json").write_text(json.dumps(result), encoding="ascii")
    print(json.dumps(result))
