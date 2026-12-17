#!/usr/bin/env python3
"""Measure an instrumented compact worker against the ordinary local panel job."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import capture_panel_receipts as trial
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import capture_panel_receipts as trial

require = trial.require


def cpu_seconds(process):
    if os.name == "nt":
        import ctypes
        times = [ctypes.c_ulonglong() for _ in range(4)]
        ok = ctypes.windll.kernel32.GetProcessTimes(ctypes.c_void_p(int(process._handle)),
                                                   *(ctypes.byref(t) for t in times))
        require(ok, "missing process times")
        return (times[2].value + times[3].value) / 10_000_000
    # The command line runs exactly one child.
    times = os.times()
    return times.children_user + times.children_system


def report(trace, output, receipts):
    lines = trace.splitlines()
    require(1 < len(lines) <= 513 and 0 < receipts < len(lines), "incomplete timing trace")
    times = []
    for request, line in enumerate(lines[:-1], 2):
        fields = re.fullmatch(rb"Q (\d+) (\d+)", line)
        require(fields and int(fields[1]) == request, "unexpected timing row")
        times.append(int(fields[2]))
    end = re.fullmatch(rb"B (\d+) (\d+)", lines[-1])
    require(end and int(end[1]) <= len(times), "invalid barrier counts")
    counters = list(map(int, re.findall(rb"\d+", output.strip().splitlines()[-1]))) if output.strip() else []
    require(len(counters) == 9 and counters[0] == 1 and counters[1] >= len(times) and
            counters[2] == 61440 * counters[1] and counters[3:] == [len(times)] * 3 + [0] * 3,
            "incomplete submissions or unexpected counters")
    return dict(counters=counters, waits=int(end[1]), blocked_us=int(end[2]), queue_us=times,
                receipts=receipts)


def measure(exe, seconds, folder):
    require(20 <= seconds <= 117, "allowed range is 20..117 seconds")
    folder.mkdir(mode=0o700)
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(seconds + 3))
    with tempfile.TemporaryDirectory() as root, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(12)
        args = trial.command("n", exe, listener.getsockname()[1], Path(root), True, True)
        with tempfile.TemporaryFile() as logs, tempfile.TemporaryFile() as timings:
            start = time.monotonic()
            with subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                  stdout=logs, stderr=timings) as process:
                try:
                    with listener.accept()[0] as link:
                        listener.close()
                        rows = trial.capture(link, seconds, folder, drain=True, compact=True)
                        require(process.wait(timeout=3) == 0, "miner failed")
                        wall = time.monotonic() - start
                        cpu = cpu_seconds(process)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
            require(timings.tell() < 65536 and logs.tell() < 1048576, "unexpected log size")
            timings.seek(0)
            logs.seek(0)
            result = report(timings.read(), logs.read(), len(rows))
    result.update(wall_s=wall, cpu_s=cpu)
    (folder / "manifest.json").write_text(json.dumps(["n", seconds, rows]), encoding="ascii")
    (folder / "perf.json").write_text(json.dumps(result), encoding="ascii")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--seconds", type=int, default=42)
    parser.add_argument("--folder", required=True, type=Path)
    args = parser.parse_args()
    exe = args.miner.resolve(strict=True)
    require(hashlib.sha256(exe.read_bytes()).hexdigest() == args.sha256, "miner checksum mismatch")
    result = measure(exe, args.seconds, args.folder)
    times = result.pop("queue_us")
    print(json.dumps(dict(result, mean_us=sum(times) / len(times), pool_acceptance_checked=False)))


if __name__ == "__main__":
    main()
