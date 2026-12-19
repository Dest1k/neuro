"""Compare publication modes starting from identical ledgers in pairs or triples."""
import csv
import statistics
import subprocess
import sys
from pathlib import Path


PAIRS = ("AB", "BA") * 6
# Each block has all six orders. Reverse adjacent blocks and rotate the second pair.
BLOCK = ("ABC", "CBA", "BCA", "ACB", "CAB", "BAC")
ROTATED = BLOCK[3:] + BLOCK[:3]
TRIPLES = BLOCK + BLOCK[::-1] + ROTATED + ROTATED[::-1]


def measure(binary, orders):
    for order in orders:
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


def check_flow(rows):
    if len(rows) != len(TRIPLES):
        raise ValueError(f"expected {len(TRIPLES)} triples")
    times = {key: [] for key in "ABC"}
    for i, (order, a, b, c) in enumerate(rows):
        if order != TRIPLES[i]:
            raise ValueError(f"unexpected order at triple {i}")
        for key, raw in zip("ABC", (a, b, c)):
            if not (raw.isascii() and raw.isdecimal() and 0 < int(raw) < 350_000_000):
                raise ValueError(f"invalid duration at triple {i}")
            times[key].append(int(raw))
    median = statistics.median
    print("median A/B/C (ns)", *(median(v) for v in times.values()))
    for x, y in ("AB", "AC", "BC"):
        delta = [u - v for u, v in zip(times[x], times[y])]
        pct = [100 * d / u for d, u in zip(delta, times[x])]
        print(x + "-" + y, "wins", sum(d > 0 for d in delta),
              "median saving (ns, %)", median(delta), median(pct))
        for first, last in ((x, y), (y, x)):
            subset = [p for p, order in zip(pct, TRIPLES)
                      if order.index(first) < order.index(last)]
            print(first + " before " + last, "wins", sum(p > 0 for p in subset),
                  "median saving (%)", median(subset))


if __name__ == "__main__":
    args = sys.argv[1:]
    flow = args[:1] == ["--flow"]
    if flow:
        args = args[1:]
    if len(args) not in (1, 2):
        raise SystemExit("usage: measure.py [--flow] CSV [BINARY]")
    path = Path(args[0])
    fields = ["order", "a_ns", "b_ns"] + (["c_ns"] if flow else [])
    validate = check_flow if flow else check
    if len(args) == 2:
        if path.exists():
            raise FileExistsError(path)
        rows = list(measure(Path(args[1]), TRIPLES if flow else PAIRS))
        validate(rows)
        with path.open("x", newline="") as out:
            csv.writer(out, lineterminator="\n").writerows([fields, *rows])
    else:
        with path.open(newline="") as source:
            header, *rows = csv.reader(source)
        if header != fields:
            raise ValueError("unexpected CSV header")
        validate(rows)
