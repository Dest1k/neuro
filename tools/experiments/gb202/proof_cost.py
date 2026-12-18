"""Recompute the PROOFCOST1 comparisons offline from relative CPU test timings."""

import json
from hashlib import sha256
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parents[3] / "docs" / "gb202-proof-cost-20261218.jsonl"
DIGEST = "2d34a21a5fe7b5856ceab83f7ee7d8cc33faae5358c4f1f95823ab5a98030776"
CELLS = {"A": (1, 1), "B": (4, 1), "C": (1, 2), "D": (4, 2)}
ORDERS = ("ABDC", "BCAD", "CDBA", "DACB")
METRICS = ("build", "verify", "sum")


def schedule():
    for block, order in enumerate(ORDERS, 1):
        for variant in ("stock", "bounds") if block % 2 else ("bounds", "stock"):
            for cell in order if variant == "stock" else reversed(order):
                yield variant, block, cell


def require(ok):
    if not ok:
        raise ValueError("inconsistent compact proof series")


def validate(rows):
    groups = {}
    for key, row in zip(schedule(), rows, strict=True):
        variant, _block, cell = key
        require((row["variant"], row["block"], row["cell"]) == key)
        workers = row["workers"]
        require(len(workers) == CELLS[cell][0])
        for worker in workers:
            calls = worker["calls"]
            require(len(calls) == 40)
            require(
                all(
                    type(worker[k]) is int and worker[k] > 0
                    for k in ("elapsed_ns", "cpu_us")
                )
            )
            end = 0
            for call in calls:
                require(len(call) == (3 if variant == "bounds" else 2))
                require(all(type(v) is int for v in call) and min(call[:2]) > 0)
                start = call[2] if variant == "bounds" else end
                require(end <= start)
                end = start + call[0] + call[1]
            require(end <= worker["elapsed_ns"])
        groups[key] = workers
    return groups


def read():
    raw = DATA.read_bytes()
    require(sha256(raw).hexdigest() == DIGEST)
    return validate(map(json.loads, raw.splitlines()))


def common_ns(workers, indices, metric):
    """Intersection of four unions of non-overlapping half-open intervals."""
    require(len(workers) == 4 and metric in METRICS)
    edges = []
    for worker in workers:
        for i in indices:
            build, verify, start = worker["calls"][i]
            left = start + (build if metric == "verify" else 0)
            right = start + build + (verify if metric != "build" else 0)
            edges.extend(((left, 1), (right, -1)))
    active = total = previous = 0
    for stamp, change in sorted(edges):
        if active == 4:
            total += stamp - previous
        active += change
        require(0 <= active <= 4)
        previous = stamp
    require(active == 0)
    return total


def duration(call, metric):
    build, verify = call[:2]
    return {"build": build, "verify": verify, "sum": build + verify}[metric]


def p95(values):
    return sorted(values)[(95 * len(values) - 1) // 100]


def change(before, after):
    return 100 * (after / before - 1)


def paired(left, right, metric):
    # Match the same input before pooling. Sibling workers share a host.
    def at(workers, k):
        return median(duration(w["calls"][k], metric) for w in workers)

    return median(change(at(left, k), at(right, k)) for k in range(1, 40))


def later(workers, metric):
    return [duration(c, metric) for w in workers for c in w["calls"][1:]]


def summary(groups):
    result = {}
    for variant in ("stock", "bounds"):
        cells = {}
        for cell, (count, _) in CELLS.items():
            runs = [groups[variant, block, cell] for block in range(1, 5)]
            workers = [w for run in runs for w in run]
            row = {
                "first_sum_ms": median(sum(w["calls"][0][:2]) for w in workers) / 1e6,
                "n": len(workers) * 39,
            }
            for metric in METRICS:
                samples = later(workers, metric)
                row[metric + "_ms"] = [median(samples) / 1e6, p95(samples) / 1e6]
            row["min_sum_ms"] = min(later(workers, "sum")) / 1e6
            if variant == "bounds" and count == 4:
                for subset, indices in (("first", range(1)), ("later", range(1, 40))):
                    row[subset + "_four_ms"] = {
                        m: [common_ns(run, indices, m) / 1e6 for run in runs]
                        for m in METRICS
                    }
            cells[cell] = row
        effects = {}
        for contrast in ("AB", "CD", "AC", "BD"):
            blocks = []
            for block in range(1, 5):
                left, right = (groups[variant, block, c] for c in contrast)
                delta = {m: paired(left, right, m) for m in METRICS}
                for metric in METRICS:
                    delta["p95_" + metric] = change(
                        p95(later(left, metric)), p95(later(right, metric))
                    )
                delta["elapsed_ns"] = change(
                    *(max(w["elapsed_ns"] for w in run) for run in (left, right))
                )
                delta["cpu_us"] = change(
                    *(sum(w["cpu_us"] for w in run) / len(run) for run in (left, right))
                )
                blocks.append(delta)
            effects[contrast] = {
                "blocks": blocks,
                "median": {
                    key: median(block[key] for block in blocks) for key in blocks[0]
                },
            }
        result[variant] = {"cells": cells, "change_pct": effects}
    return result


if __name__ == "__main__":
    print(json.dumps(summary(read()), indent=2, allow_nan=False))
