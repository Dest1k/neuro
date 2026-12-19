"""Measure the synthetic CPU ledger. Pass the probe path or --check CSV."""
import csv
import io
import statistics
import subprocess
import sys
from pathlib import Path

FIELDS = ["pair", "order", "arm", "series", "first_claim_ns", "remaining_claims_ns", "cycle_ns"]
ORDERS = ("AB", "BA") * 6
RECOVERY = ("A disk_skip=64 reserved=1 executed=0 clean_skip=1\n"
            "B disk_skip=512 reserved=1 executed=0 clean_skip=1\n")


def collect(binary):
    rows = []
    for pair, order in enumerate(("AB", "BA") + ORDERS, -1):
        p = subprocess.run([binary, order], check=True, text=True, capture_output=True, timeout=30)
        if p.stderr != RECOVERY:
            raise ValueError("unconfirmed recovery")
        reader = csv.reader(io.StringIO(p.stdout))
        if next(reader) != FIELDS[2:]:
            raise ValueError("unexpected probe header")
        batch = [[str(pair), order, *row] for row in reader]
        check_pair(pair, order, batch)
        if pair > 0:
            rows.extend(batch)
    return rows


def check_pair(pair, order, rows):
    if len(rows) != 32:
        raise ValueError("incomplete pair")
    for i, row in enumerate(rows):
        if len(row) != len(FIELDS) or row[:4] != [str(pair), order, order[i // 16], str(i % 16 + 1)]:
            raise ValueError("out-of-order sample")
        first, rest, total = map(int, row[4:])
        if min(first, rest) <= 0 or first + rest > total:
            raise ValueError("invalid intervals")


def report(rows):
    if len(rows) != 32 * len(ORDERS):
        raise ValueError("incomplete comparison")
    costs = []
    for i, order in enumerate(ORDERS):
        pair = rows[32*i:32*(i+1)]
        check_pair(i + 1, order, pair)
        costs.append({arm: sum(int(r[6]) for r in pair if r[2] == arm) / 1024000 for arm in "AB"})
    median = statistics.median
    for arm in "AB":
        series = [r for r in rows if r[2] == arm]
        print(arm, "median cycle us/slot", median(c[arm] for c in costs),
              "first claim us (1,9 vs others)", *(
                  median(int(r[4]) for r in series if (r[3] in ("1", "9")) == special) / 1000
                  for special in (True, False)), file=sys.stderr)
    for subset in ("AB", "BA", "all"):
        delta = [c["A"] - c["B"] for order, c in zip(ORDERS, costs)
                 if subset in (order, "all")]
        print(subset, "B faster", sum(v > 0 for v in delta), "/", len(delta),
              "median A-B us/slot", median(delta), file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        with Path(sys.argv[2]).open(newline="", encoding="ascii") as f:
            data = csv.reader(f)
            if next(data) != FIELDS:
                raise ValueError("unexpected CSV header")
            report(list(data))
    elif len(sys.argv) == 2:
        rows = collect(Path(sys.argv[1]).resolve(strict=True))
        report(rows)
        output = csv.writer(sys.stdout, lineterminator="\n")
        output.writerow(FIELDS)
        output.writerows(rows)
    else:
        sys.exit("measure.py PROBE | --check CSV")
