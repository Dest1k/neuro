"""Offline cost breakdown for the AUTHORITY64 Spark measurement only."""

import csv
from pathlib import Path
from statistics import median

from tools.clock_spark63 import replay

SIDES = ("before", "after")
PARTS = ("files", "show_pre", "other_units", "show_post", "chronyc", "verify")
GROUPS = (*PARTS, "total")


def records():
    path = Path(__file__).resolve().parents[1] / "docs" / "gb202-spark64-20261220.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def evaluate(rows):
    result = replay(rows)
    columns = [f"{side}_{part}_ns" for side in SIDES for part in GROUPS] + ["udp_ns"]
    if any(rows[-1][k] for k in columns):
        raise ValueError("unexpected terminal timings")
    samples = rows[:-1]
    totals = {part: [] for part in GROUPS}
    outside = []
    for row in samples:
        values = {key: int(row[key]) for key in columns}
        if min(values.values()) < 0 or values["udp_ns"] == 0:
            raise ValueError("duration")
        for side in SIDES:
            total = sum(values[f"{side}_{k}_ns"] for k in PARTS)
            if total != values[f"{side}_total_ns"] or not 0 < total < 300_000_000:
                raise ValueError("snapshot total")
        for part in GROUPS:
            totals[part].append(sum(values[f"{s}_{part}_ns"] for s in SIDES))
        span = int(row["span_ns"])
        if totals["total"][-1] + values["udp_ns"] > span:
            raise ValueError("overrun")
        outside.append(int(row["rtt_ns"]) - span)
    result["paired_ns"] = {k: median(v) for k, v in totals.items()}
    result["udp_ns"] = median(int(r["udp_ns"]) for r in samples)
    result["outside_max_ns"] = max(outside)
    result["outside_max_sample"] = outside.index(max(outside)) + 1
    return result


if __name__ == "__main__":
    print(evaluate(records()))
