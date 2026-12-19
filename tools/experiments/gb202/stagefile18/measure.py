"""Alternate publication modes with identical initial ledgers within each pair."""
import csv
import statistics
import subprocess
import sys
from pathlib import Path


def measure(binary):
    for i in range(12):
        order = ("AB", "BA")[i % 2]
        line = subprocess.check_output([str(binary.resolve()), order], text=True, timeout=60)
        yield line.strip().split(",")


def check(rows):
    if len(rows) != 12:
        raise ValueError("expected 12 pairs")
    base, stage = [], []
    for i, (order, a, b) in enumerate(rows):
        if order != ("AB", "BA")[i % 2] or min(int(a), int(b)) <= 0:
            raise ValueError(f"invalid pair {i}")
        base.append(int(a))
        stage.append(int(b))
    delta = [a - b for a, b in zip(base, stage)]
    print("median A/B/paired saving (ns)", *(statistics.median(v) for v in (base, stage, delta)))
    print("wins, paired median ns by order", sum(d > 0 for d in delta),
          statistics.median(delta[::2]), statistics.median(delta[1::2]))
    print("median paired saving (%)", statistics.median(100 * d / a for d, a in zip(delta, base)))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    fields = ["order", "a_ns", "b_ns"]
    if len(sys.argv) == 3:
        rows = list(measure(Path(sys.argv[2])))
        check(rows)
        with path.open("x", newline="") as out:
            csv.writer(out, lineterminator="\n").writerows([fields, *rows])
    else:
        with path.open(newline="") as source:
            header, *rows = csv.reader(source)
        if header != fields:
            raise ValueError("unexpected CSV header")
        check(rows)
