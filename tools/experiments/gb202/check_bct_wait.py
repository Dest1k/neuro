"""Measure supervisor wait overhead on an isolated local CPU child.

The child exits 1 with no output, like a successful absence check. This
exercises only subprocess waiting. No host process enumeration or GPU access.
"""
import csv
import statistics
import subprocess
import sys
import time

CHILD = """
import os, sys, time
deadline = time.process_time_ns() + int(sys.argv[1]) * 1000000
while time.process_time_ns() < deadline:
    sum(range(500))
os._exit(1)
"""


def measure(cpu_ms, pipe):
    start = time.monotonic_ns()
    proc = subprocess.run(
        [sys.executable, "-IBS", "-c", CHILD, str(cpu_ms)],
        stdout=subprocess.PIPE if pipe else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=1,
    )
    elapsed = time.monotonic_ns() - start
    if proc.returncode != 1 or proc.stdout != (b"" if pipe else None):
        raise RuntimeError("Unexpected child status or output")
    return elapsed


def main():
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["child_cpu_ms", "order", "pair", "devnull_ns", "pipe_ns", "delta_ns"])
    for ms in (32, 72):
        rows = []
        for pair in range(8):
            variants = (False, True) if pair % 2 == 0 else (True, False)
            times = {pipe: measure(ms, pipe) for pipe in variants}
            row = (times[False], times[True], times[True] - times[False])
            rows.append(row)
            writer.writerow([ms, "pipe-first" if variants[0] else "devnull-first", pair + 1, *row])
        print(ms, "median ms", *(round(statistics.median(col) / 1e6, 3) for col in zip(*rows)),
              "faster", sum(r[2] < 0 for r in rows), "of", len(rows), file=sys.stderr)


if __name__ == "__main__":
    main()
