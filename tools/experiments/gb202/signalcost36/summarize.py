# SPDX-License-Identifier: MIT
"""Check matched observations and report pairwise medians in microseconds."""

import csv
import sys
from collections import Counter
from itertools import permutations
from statistics import median

MODES = ("stock", "fresh", "reuse")


def summarize(path):
    with open(path, newline="", encoding="ascii") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 6 * 24 * 3:
        raise ValueError("expected six series of 24 triples")
    orders = Counter()
    groups = []
    seeds = {}
    releases = []
    for i in range(0, len(rows), 3):
        triple = rows[i : i + 3]
        series, iteration = divmod(i // 3, 24)
        order = tuple(r["mode"] for r in triple)
        if sorted(order) != sorted(MODES):
            raise ValueError("missing or duplicate mode")
        orders[series, order] += 1
        values = {}
        for pos, row in enumerate(triple):
            key = tuple(int(row[k]) for k in ("series", "iteration", "order"))
            if key != (series, iteration, pos):
                raise ValueError("unexpected series, iteration or order")
            inputs = tuple(bytes.fromhex(row[k]) for k in ("previous_seed", "next_seed", "retired_seed"))
            if len(set(inputs)) != 3 or any(len(seed) != 32 for seed in inputs):
                raise ValueError("invalid or overlapping seeds")
            if seeds.setdefault(iteration, inputs) != inputs:
                raise ValueError("unmatched inputs")
            elapsed, release = int(row["prepare_ns"]), int(row["release_ns"])
            if elapsed <= 0 or release < 0 or (row["mode"] == "fresh") != (release > 0):
                raise ValueError("invalid preparation or release time")
            values[row["mode"]] = elapsed
            if release:
                releases.append(release)
        groups.append(values)
    if len(set(seeds.values())) != 24 or any(
        orders[s, order] != 4 for s in range(6) for order in permutations(MODES)
    ):
        raise ValueError("unbalanced measurements")
    for i in range(24):
        if len({tuple(groups[j]) for j in range(i, len(groups), 24)}) != 6:
            raise ValueError("missing order for a seed triple")
    print("series stock_us fresh_us reuse_us paired_reuse_minus_stock_us reuse_wins")
    for s in range(7):
        sample = groups[s * 24 : (s + 1) * 24] if s < 6 else groups
        times = [median(r[m] for r in sample) / 1000 for m in MODES]
        delta = [r["reuse"] - r["stock"] for r in sample]
        print(s + 1 if s < 6 else "all", *times, median(delta) / 1000, sum(d < 0 for d in delta))
    print("paired_fresh_over_stock", median(r["fresh"] / r["stock"] for r in groups))
    print("reuse_beats_fresh", sum(r["reuse"] < r["fresh"] for r in groups))
    print("release_us", median(releases) / 1000)
    for position in range(3):
        differences = [r["reuse"] - r["stock"] for r in groups if tuple(r)[position] == "reuse"]
        print("reuse_position", position + 1, "paired_delta_us", median(differences) / 1000)


if __name__ == "__main__":
    summarize(sys.argv[1])
