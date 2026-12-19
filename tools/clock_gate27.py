"""Offline summaries only. No transport, polling, or permission to operate."""

import json
import sys
from datetime import datetime

from tools.clock_demand25 import decode

COUNTS = ("active", "queued", "unknown", "clients", "frozen")
FLAGS = (
    "busy",
    "paused",
    "complete",
    "populated",
    "same_group",
    "freeze_requested",
    "tcp_drained",
)


def objections(row):
    """Report vetoes for one observation. An empty list still needs the operator checks."""
    problems = []
    for name in COUNTS:
        if type(row.get(name)) is not int or row[name] != 0:
            problems.append(name)
    for name in FLAGS:
        if row.get(name) is not (
            name in ("complete", "populated", "same_group", "tcp_drained")
        ):
            problems.append(name)
    return problems


def summary(rows):
    n = unknown = partial = peak = 0
    with_busy = without_busy = still_engine = 0
    removed = fall_zero = 0
    previous = None
    for row in rows:
        n += 1
        try:
            gate, engine, _, key, _ = decode(row)
            moment = datetime.fromisoformat(row["ts"])
            if moment.tzinfo is None:
                raise ValueError("timezone")
        except (TypeError, ValueError, KeyError, OverflowError):
            partial += 1
            previous = None
            continue
        m = row["m"]
        count = m["unknown_count"]
        if count:
            unknown += 1
            peak = max(peak, count)
            if m["active_count"] or m["queued_count"]:
                with_busy += 1
            else:
                without_busy += 1
            still_engine += engine
        if previous:
            before, ident, last = previous
            if (
                ident == key[0]
                and 9 <= (moment - before).total_seconds() <= 11
                and last
                and not count
            ):
                removed += 1
                fall_zero += gate and engine
        previous = moment, key[0], count
    return {
        "rows": n,
        "unusable": partial,
        "unknown_present": unknown,
        "also_active_or_queued": with_busy,
        "neither_active_nor_queued": without_busy,
        "engine_zero_with_unknown": still_engine,
        "max_unknown": peak,
        "positive_to_zero": removed,
        "zero_gate_and_engine_at_fall": fall_zero,
    }


if __name__ == "__main__":
    print(json.dumps(summary(map(json.loads, sys.stdin)), sort_keys=True))
