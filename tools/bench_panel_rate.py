#!/usr/bin/env python3
"""Measure a standalone NEURO CUDA worker under an existing GPU lease.

This is a fixed v3 loopback job with a target of one. No public submissions.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_inference import miner_report, notify
else:
    from .bench_inference import miner_report, notify

WIDTHS = (1024, 2048, 4096, 5120, 8192, 16384)
HEIGHTS = (1024, 1536, 2048, 4096, 8192)
COMPACT = (1536, 5120)


def supported(rows, cols, wide, batch, compact):
    if type(rows) is not int or type(cols) is not int or rows not in HEIGHTS or cols not in WIDTHS:
        return False
    if compact or rows == 1536 or cols == 5120:
        return batch and not wide and (rows, cols) == COMPACT
    if wide or batch:
        return (rows, cols) == (1024, 8192)
    return rows == 1024 or cols == 8192


def steady_work(output, seconds, warmup, rows, cols, final_tiles):
    """Compare completed attempts on the worker's own monotonic clock."""
    records = []
    per_attempt = rows * cols // 128
    for line in output.splitlines():
        if not line.startswith(b"NPROG1"):
            continue
        fields = line.split()
        if len(fields) != 4 or fields[0] != b"NPROG1" or fields[3] != b"-2":
            raise ValueError("invalid standalone progress")
        stamp, tiles = map(int, fields[1:3])
        if (stamp < 0 or tiles < 0 or tiles > final_tiles or tiles % per_attempt or
                records and (stamp <= records[-1][0] or tiles < records[-1][1])):
            raise ValueError("inconsistent progress counters")
        records.append((stamp, tiles))
    if not records:
        raise ValueError("missing progress counters")
    origin = records[0][0]
    start = origin + warmup * 1_000_000_000
    end = origin + seconds * 1_000_000_000
    points = [(stamp, tiles) for stamp, tiles in records if start <= stamp < end]
    if (len(points) < 2 or points[0][0] - start > 250_000_000 or
            end - points[-1][0] > 250_000_000 or records[-1][0] >= end + 250_000_000):
        raise ValueError("incomplete steady window")
    (lo, initial), (hi, final) = points[0], points[-1]
    duration = (hi - lo) / 1e9
    return dict(warmup_seconds=warmup, start_s=(lo - origin) / 1e9, end_s=(hi - origin) / 1e9,
                samples=len(points), seconds=duration, attempts=(final - initial) // per_attempt,
                checked_tiles=final - initial, th_s=(final - initial) * 128 * 4096 / 1e12 / duration)


def measure(exe, seconds, device, cols, wide=False, rows=1024, batch=False, compact=False, warmup=None):
    if warmup is not None and (type(warmup) is not int or not 0 <= warmup <= seconds - 2):
        raise ValueError("warmup must leave at least two measured seconds")
    if not 5 <= seconds <= 120 or device < 0 or not supported(rows, cols, wide, batch, compact):
        raise ValueError("invalid device, duration or panel shape")
    with tempfile.TemporaryDirectory(prefix="neuro-rate-") as directory, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        root = Path(directory)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        wallet = "fixture-" + secrets.token_hex(8)
        profile = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1],
                       tls=False, wallet=wallet, worker="test", device=device,
                       backend="cuda", rows=1024 if compact else rows, cols=1024 if wide or compact else cols,
                       journal="job.ledger")
        (root / "profile.json").write_text(json.dumps(profile), encoding="ascii")
        cmd = [Path(exe).resolve(strict=True), "--config", "profile.json"]
        if wide:
            cmd.append("--wide")
        if compact:
            cmd.append("--compact")
        if batch:
            cmd.append("--batch")
        if warmup is not None:
            cmd.append("--progress")
        start = time.perf_counter()
        env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(seconds))
        with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                with notify(listener, proc, wallet, start + 10):
                    output, _ = proc.communicate(timeout=seconds + 8)
                elapsed = time.perf_counter() - start
                if proc.returncode:
                    raise RuntimeError("miner did not exit cleanly")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=4)
        suffix = ".compact1536" if compact else ".wide8192" if wide else ""
        journal = root / ("job.ledger" + suffix)
        if (json.loads((root / "profile.json").read_text(encoding="ascii")) != profile
                or not journal.is_file() or journal.stat().st_size == 0
                or suffix and (root / "job.ledger").exists()):
            raise RuntimeError("expected unchanged profile and separate nonempty journal")
        sample = miner_report(output, elapsed, cols=cols, rows=rows)
        if not sample["attempts"] or elapsed < seconds * .95:
            raise RuntimeError("worker stopped early")
        sample.update(rows=rows, cols=cols, batch=batch, configured_seconds=seconds,
                      configured_th_s=sample["th_s"] * elapsed / seconds)
        if warmup is not None:
            sample["steady"] = steady_work(output, seconds, warmup, rows, cols, sample["checked_tiles"])
        return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--rows", type=int, choices=HEIGHTS)
    parser.add_argument("--cols", type=int, nargs="+", choices=WIDTHS)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--wide", action="store_true", help="use --wide for the 8192-column runs")
    parser.add_argument("--compact", action="store_true", help="use 1536x5120 from a square profile with --batch")
    parser.add_argument("--batch", action="store_true", help="batch standalone CUDA 1024x8192 or 1536x5120 attempts")
    parser.add_argument("--warmup", type=int, help="exclude this many initial seconds from a separate steady rate")
    args = parser.parse_args()
    if args.warmup is not None and not 0 <= args.warmup <= args.seconds - 2:
        parser.error("--warmup must leave at least two measured seconds")
    if args.cols is None and not args.compact:
        parser.error("--cols is required unless using --compact")
    args.rows = args.rows or (COMPACT[0] if args.compact else 1024)
    args.cols = args.cols or [COMPACT[1]]
    if args.device < 0 or not 5 <= args.seconds <= 120 or len(args.cols) * args.seconds > 240:
        parser.error("use a nonnegative device and 5..120 s per run, at most 240 s total")
    if args.wide and (args.compact or args.rows != 1024):
        parser.error("--wide requires 1024 rows without --compact")
    if any(not supported(args.rows, cols, args.wide and cols == 8192, args.batch, args.compact)
           for cols in args.cols):
        parser.error("unsupported mode or shape. 1536x5120 requires --batch without --wide")
    results = [measure(args.miner, args.seconds, args.device, cols, args.wide and cols == 8192,
                       rows=args.rows, batch=args.batch, compact=args.compact, warmup=args.warmup)
               for cols in args.cols]
    medians = {w: statistics.median(r["th_s"] for r in results if r["cols"] == w)
               for w in sorted(set(args.cols))}
    print(json.dumps(dict(samples=results, median_wall_th_s=medians, device=args.device, rows=args.rows,
                          batch=args.batch,
                          executable_sha256=hashlib.sha256(args.miner.read_bytes()).hexdigest(),
                          pool_acceptance_checked=False), allow_nan=False))


if __name__ == "__main__":
    main()
