"""One-at-a-time CPU API costs, paired by process order and job sequence."""
import csv
import statistics
import subprocess
import sys
from pathlib import Path

FIELDS = ["pair", "step", "mode", "series", "first_ns", "rest_ns", "panels"]
PAIRS = 12
MEASURED = 16


def order(pair):
    return ("single", "batch") if pair % 2 == 0 else ("batch", "single")


def validate(rows):
    if len(rows) != PAIRS * 2 * MEASURED:
        raise ValueError("unexpected series count")
    for pos, values in enumerate(rows):
        run, series = divmod(pos, MEASURED)
        pair, step = divmod(run, 2)
        i, j, mode, n, first, rest, panels = values
        if (int(i), int(j), mode, int(n)) != (pair, step, order(pair)[step], series + 2):
            raise ValueError(f"unexpected series identity at row {pos}")
        if int(panels) != 64 or min(int(first), int(rest)) <= 0:
            raise ValueError(f"invalid counters at row {pos}")


def measure(binary):
    rows = []
    for i in range(PAIRS):
        for j, mode in enumerate(order(i)):
            output = subprocess.check_output([binary, mode], text=True, timeout=60)
            sample = list(csv.reader(output.splitlines()))
            if len(sample) != MEASURED:
                raise ValueError(f"incomplete {mode} run in pair {i}")
            rows.extend([[i, j, *row] for row in sample])
    validate(rows)
    return rows


def report(rows):
    validate(rows)
    for label, fn in [
        ("first", lambda first, rest: first),
        ("later", lambda first, rest: rest / 63),
        ("all", lambda first, rest: (first + rest) / 64),
    ]:
        paired = []
        for i in range(PAIRS):
            def average(mode):
                return statistics.mean(fn(int(first), int(rest))
                    for pair, _, name, _, first, rest, _ in rows
                    if int(pair) == i and name == mode)
            paired.append((average("single"), average("batch")))
        a, b = zip(*paired)
        diff = [y - x for x, y in paired]
        print(label, "median ns per call single/batch, paired batch-single ns",
              statistics.median(a), statistics.median(b), statistics.median(diff))
        print("paired median ns by order", statistics.median(diff[::2]), statistics.median(diff[1::2]))
        print("batch faster", sum(x < 0 for x in diff), "median change (%)",
              statistics.median(100 * (y - x) / x for x, y in paired))


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: measure.py data.csv [batchentry20]")
    path = Path(sys.argv[1])
    if len(sys.argv) == 3:
        if path.exists():
            raise SystemExit("choose a new CSV path")
        observed = measure(Path(sys.argv[2]).resolve())
        with path.open("x", newline="") as stream:
            csv.writer(stream, lineterminator="\n").writerows([FIELDS, *observed])
    with path.open(newline="") as stream:
        header, *data = csv.reader(stream)
    if header != FIELDS:
        raise ValueError("unexpected CSV header")
    report(data)
