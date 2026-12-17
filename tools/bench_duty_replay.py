"""Replay a recorded duty schedule on a standalone GPU worker under a lease."""
import argparse
from bisect import bisect_right
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

if __package__:
    from .bench_inference import miner_report, notify
    from .inference_control import Decision, Writer
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_inference import miner_report, notify
    from inference_control import Decision, Writer

# Observed per-device grants from four-card run 10, calls 4 through 6.
# One entry per change, rounded to milliseconds since request start.
DECODE = (
    (4146, ((1801, 9), (1972, 17), (2140, 26), (2309, 35), (2478, 44),
            (2645, 53), (2813, 58), (3019, 67), (3186, 76), (3354, 84),
            (3524, 93), (3693, 102), (3860, 110), (4029, 118))),
    (4099, ((1794, 7), (1964, 16), (2134, 8), (2303, 17), (2463, 25),
            (2628, 32), (2795, 41), (2964, 51), (3130, 58), (3299, 67),
            (3464, 76), (3631, 85), (3796, 94), (3965, 102))),
    (3494, ((2982, 9), (3152, 15), (3324, 24), (3493, 34))),
)


def plan():
    transitions = [(0, 1000)]
    windows = []
    ms = 3000
    for length, levels in DECODE:
        transitions.append((ms, 0))
        transitions.extend((ms + t, v) for t, v in levels)
        windows.append((ms, ms + levels[0][0], ms + length))
        ms += length
        transitions.append((ms, 1000))
        ms += 1000
    # Stop sending a positive grant and require the miner to fail closed.
    transitions.append((ms, 1000))
    return transitions, windows, ms


def summarize(rows, windows, end):
    """Use a stable pause as the starting count, including the first resumed attempt."""
    if any(not (0 < b[0] - a[0] <= 150 and b[1] >= a[1])
           for a, b in zip(rows, rows[1:]) if 2500 <= a[0] < end + 1300):
        raise ValueError("stale or regressing counters")

    def interval(lo, hi, low_rate, high_rate):
        data = [(t, n, g) for t, n, g in rows if lo <= t <= hi]
        if len(data) < 2 or data[0][0] - lo > 150 or hi - data[-1][0] > 150:
            raise ValueError("insufficient progress coverage")
        if any(not low_rate <= g <= high_rate for t, n, g in data):
            raise ValueError("worker did not observe scheduled duty")
        return data

    phases = []
    for begin, partial, stop in windows:
        held = interval(begin + 200, partial - 10, 0, 0)
        work = interval(partial + 25, stop - 10, 1, 999)
        full = interval(stop + 200, stop + 950, 1000, 1000)
        if held[0][1] != held[-1][1] or full[-1][1] <= full[0][1]:
            raise ValueError("failed hold or resume")
        phases.append(dict(hold=held[-1][1] - held[0][1],
                           partial=work[-1][1] - held[-1][1],
                           sampled_ms=round(work[-1][0] - partial, 1),
                           resume=full[-1][1] - full[0][1]))
    lost = interval(end + 600, end + 1300, -1, -1)
    if lost[0][1] != lost[-1][1] or not any(p['partial'] for p in phases):
        raise ValueError("failed signal expiry or no partial work")
    return phases


def measure(exe, device):
    transitions, windows, end = plan()
    with tempfile.TemporaryDirectory(prefix="neuro-duty-") as directory, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        root = Path(directory)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        wallet = "fixture-" + secrets.token_hex(8)
        profile = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1], tls=False,
                       wallet=wallet, worker="test", device=device, backend="cuda",
                       rows=1024, cols=1024, journal="job.ledger")
        (root / "profile.json").write_text(json.dumps(profile), encoding="ascii")
        cmd = [Path(exe).resolve(strict=True), "--config", "profile.json",
               "--inference-state", "duty.txt", "--progress"]
        env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS="24")
        with Writer(root / "duty.txt").owned() as writer, (root / "run.log").open("w+b") as log, \
                subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT) as proc:
            try:
                with notify(listener, proc, wallet, time.perf_counter() + 8):
                    start = time.perf_counter_ns()
                    while True:
                        ms = (time.perf_counter_ns() - start) / 1e6
                        if proc.poll() is not None:
                            raise RuntimeError("early exit")
                        idx = bisect_right(transitions, (ms, 1001)) - 1
                        writer.send(Decision(transitions[idx][1], False, "recorded"))
                        if ms >= end:
                            break
                        time.sleep(max(0, min(.06, (transitions[idx + 1][0] - ms) / 1000)))
                    proc.wait(timeout=10)
                    elapsed = (time.perf_counter_ns() - start) / 1e9
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
            if proc.returncode:
                raise RuntimeError("unclean worker exit")
            log.seek(0)
            output = log.read()
        report = miner_report(output, elapsed)
        rows = []
        for line in output.splitlines():
            if line.startswith(b"NPROG1 "):
                t, tiles, grant = map(int, line.split()[1:])
                rows.append(((t - start) / 1e6, tiles // 8192, grant))
        return dict(total=report["attempts"], windows=summarize(rows, windows, end), expired=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--device", type=int, default=0)
    args = parser.parse_args()
    if args.device < 0:
        parser.error("device must be nonnegative")
    print(json.dumps(measure(args.miner, args.device)))
