"""Local CPU timing experiment only. Never invoke a worker or a gateway."""

import json
from pathlib import Path
from statistics import median
import sys
import tempfile
import threading
import time


def measure(audit, interval, repetitions=30):
    """Time the same audit with one independent 9 ms timer in this process."""
    baseline = sys.getswitchinterval()
    ready, stop = threading.Event(), threading.Event()
    ticks, durations = [], []

    def observe():
        ticks.append(time.monotonic_ns())
        ready.set()
        while not stop.wait(.009):
            ticks.append(time.monotonic_ns())

    observer = threading.Thread(target=observe)
    observer.start()
    try:
        if not ready.wait(2):
            raise TimeoutError("local timer unavailable")
        sys.setswitchinterval(interval)
        for _ in range(repetitions):
            start = time.monotonic_ns()
            audit()
            durations.append(time.monotonic_ns() - start)
    finally:
        stop.set()
        sys.setswitchinterval(baseline)
        observer.join()
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    if not gaps:
        raise ValueError("no complete timer intervals")
    return durations, gaps


def prefix(source, dest, end):
    # Recreate an input prefix for profiling only. Keep the entire source
    # untouched. Never turn this incomplete trial into a completed report.
    lines = source.read_bytes().splitlines(keepends=True)
    split = next(i for i, line in enumerate(lines)
                 if line.startswith(b"NPROG1 ") and int(line.split()[1]) > end)
    data = b"".join(lines[:split])
    if not data or b"NPIPE1" in data:
        raise ValueError("expected an open pipe at the end of the last HOLD")
    dest.parent.mkdir()
    dest.write_bytes(data)


def probe(package, source):
    # Use the verified BOUNDED193 module on a private temporary directory.
    sys.path.insert(0, str(package))
    from bench_resident_loopback import _audit
    report = json.loads((source / "result.json").read_bytes())
    phases = report["phases"]
    if (report["finished"] is not False or report["devices"] != [0, 1, 2, 3]
            or [p["name"] for p in phases] != ["cold", "warmup", "warm_hold"]):
        raise ValueError("expected interrupted B37")
    expected = json.dumps(phases, sort_keys=True)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for rank in "0123":
            prefix(source / rank / "output", root / rank / "output", phases[-1]["last_ns"])

        def replay():
            _audit(root, report)

        replay()
        runs = {5: [], 1: []}
        for switch_ms in (5, 1, 1, 5, 1, 5, 5, 1):
            durations, gaps = measure(replay, switch_ms / 1000)
            if json.dumps(report["phases"], sort_keys=True) != expected:
                raise ValueError("replay changed the phase evidence")
            runs[switch_ms].append((durations, gaps))
        for switch, samples in runs.items():
            timings = [v for costs, _ in samples for v in costs]
            intervals = [v for _, gaps in samples for v in gaps]
            print(json.dumps(dict(switch_ms=switch, audits=len(timings),
                                  audit_median_ms=median(timings) / 1e6,
                                  intervals=len(intervals), gap_median_ms=median(intervals) / 1e6,
                                  max_by_run_ms=[max(gaps) / 1e6 for _, gaps in samples],
                                  at_least_50ms=sum(v >= 50_000_000 for v in intervals))))


if __name__ == "__main__":
    probe(*(Path(s).resolve() for s in sys.argv[1:]))
