"""Offline fresh26 timing budgets without mixing BOOTTIME and perf_counter_ns."""

import json
from pathlib import Path
import sys

FRESH26_NS = 180_000_000


def budget(settled, success, wresume):
    parallel_start, parallel_end = settled["spans_ns"]["parallel"]
    record_end = settled["t"][1]
    fresh = success["fresh88_ns"]
    oldest = min(fresh.values())
    proof = wresume["proof"]
    if not proof:
        raise ValueError("missing first-admission evidence")
    admitted = [row["first_admitted_ns"] for row in proof.values()]
    for value in (parallel_start, parallel_end, record_end, oldest, *admitted):
        if type(value) is not int:
            raise ValueError("invalid BOOTTIME timestamp")
    if not parallel_start <= parallel_end or not oldest <= min(admitted):
        raise ValueError("non-monotonic evidence")
    first_record = record_end - parallel_start
    tails = [value - fresh["end"] for value in admitted]
    ages = [value - oldest for value in admitted]
    grants = sorted({row["settled_to_grant"]
                     for row in wresume["handoff_ns"].values()})
    return {
        "first_parallel_ns": parallel_end - parallel_start,
        "first_record_ns": first_record,
        "first_record_margin_ns": FRESH26_NS - first_record,
        "second_full_ns": fresh["end"] - fresh["begin"],
        "second_isolation_ns": fresh["isolation_end"] - fresh["isolation_start"],
        "second_tail_to_first_admitted_ns": dict(min=min(tails), max=max(tails)),
        "age_to_first_admitted_ns": dict(min=min(ages), max=max(ages)),
        "publication_timestamp_known": False,
        "worker_settled_to_grant_ns": grants,
    }


def load(path):
    return json.loads(Path(path).read_bytes())


def main():
    if len(sys.argv) != 4:
        raise SystemExit("usage: age130.py settled.json success.json wresume.json")
    print(json.dumps(budget(*(load(path) for path in sys.argv[1:])),
                     sort_keys=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
