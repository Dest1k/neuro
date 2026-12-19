"""Paired CPU-only replay of one batch path at two widths."""
import csv
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

FIELDS = ["pair", "step", "limit", "scan_calls", "max_width", "attempts", "before_wait",
          "interval_ns", "next_ns", "full_ns"]
PAIRS = 12


def order(pair):
    return (1, 32) if pair % 2 == 0 else (32, 1)


def check_row(row, pair, step, width):
    if len(row) != len(FIELDS):
        raise ValueError(f"wrong column count in pair {pair}")
    i, j, expected, calls, maximum, attempts, waits, interval, prep, full = row
    if (i, j, expected, maximum, attempts, waits) != (pair, step, width, width, 513, 8):
        raise ValueError(f"invalid counters in pair {pair}")
    # Under synthetic all-miss input no result occupies a queue slot.
    if calls != (513 + width - 1) // width or not 0 < prep <= interval <= full:
        raise ValueError(f"unexpected grouping or timing in pair {pair}")


def run(build, dest):
    def invoke(width, cwd, *args):
        return subprocess.check_output([build / f"batchwidth19_{width}", *args],
                                       cwd=cwd, timeout=60, text=True).strip()

    rows = []
    for width in (1, 32):
        # Recovery checks with extra snapshot copies stay outside the measured pairs.
        with tempfile.TemporaryDirectory() as root:
            data = invoke(width, root, str(width))
            check_row([-1, 0, *map(int, data.split(","))], -1, 0, width)
    for i in range(PAIRS):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            invoke(32, work, "init")
            for j, width in enumerate(order(i)):
                data = invoke(width, work, str(width), "measure")
                row = [i, j, *map(int, data.split(","))]
                check_row(row, i, j, width)
                rows.append(row)
            left = (work / "end-1").read_bytes()
            if not left or left != (work / "end-32").read_bytes():
                raise ValueError(f"final checkpoints diverged in pair {i}")
    with dest.open("x", newline="") as out:
        csv.writer(out, lineterminator="\n").writerows([FIELDS, *rows])


def report(path):
    with path.open(newline="") as source:
        header, *data = csv.reader(source)
    if header != FIELDS or len(data) != 2 * PAIRS:
        raise ValueError("unexpected CSV schema or pair count")
    grouped = {1: [], 32: []}
    for offset, raw in enumerate(data):
        i, j = divmod(offset, 2)
        width = order(i)[j]
        row = list(map(int, raw))
        check_row(row, i, j, width)
        grouped[width].append(row)
    for col in ("full_ns", "interval_ns", "next_ns"):
        k = FIELDS.index(col)
        a, b = ([row[k] for row in grouped[w]] for w in (1, 32))
        diffs = [x - y for x, y in zip(a, b)]
        print(col, "medians for 1, 32 and paired 1-32", statistics.median(a),
              statistics.median(b), statistics.median(diffs))
        print("median 1-32 by order", statistics.median(diffs[::2]), statistics.median(diffs[1::2]))
        print("width 32 faster", sum(v > 0 for v in diffs), "median saving percent",
              statistics.median(100 * d / x for d, x in zip(diffs, a)))


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: measure.py data.csv [build-directory]")
    output = Path(sys.argv[1])
    if len(sys.argv) == 3:
        if output.exists():
            raise SystemExit("choose a new CSV path")
        run(Path(sys.argv[2]).resolve(), output)
    report(output)
