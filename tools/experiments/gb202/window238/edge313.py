# SPDX-License-Identifier: MIT
"""Project existing EDGEWAIT313 trials and pair them in recorded order. No timing runs."""
import json
from hashlib import sha256
from pathlib import Path
from statistics import median

if __package__:
    from .triplet315 import triplet
else:
    from triplet315 import triplet


METHODS = ("original", "poll", "notify")
METRICS = ("wait_ns", "cycle_ns", "cpu_ns", "loops", "reads", "notifications")
PIN = "dbe9406aaab73d6fbccfe44fb9f280932f0e4da427d9e05465f8c4b9533ee964"


def project(raw):
    """Keep groups and original positions. Ignore separately aggregated summary maxima."""
    data = json.loads(raw)
    if data["schema"] != "edge_wait313.v1" or "status" in data:
        raise ValueError("unscored block")
    prev = -1
    blocks = []
    for series in data["series"]:
        rows = series["raw"]
        if len(rows) != 18 or series["replay"] != dict.fromkeys(METHODS, True):
            raise ValueError("incomplete block")
        groups = []
        for i in range(0, 18, 3):
            group = []
            for pos, r in enumerate(rows[i:i+3]):
                if (r["order_index"] != pos or r["detected_ns"] <= prev
                        or r["cycle_ns"] != r["start_ns"] + r["wait_ns"] + r["join_ns"]
                        or r["ready_calls"] != r["loops"] or r["current_calls"] != r["loops"]):
                    raise ValueError("invalid trial")
                prev = r["detected_ns"]
                group.append([METHODS.index(r["variant"]), *(r[k] for k in METRICS)])
            groups.append(group)
        measure(groups)
        blocks.append(dict(scenario=series["scenario"], cost=series["cost_iterations"], groups=groups))
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("different source")
    return blocks


def measure(groups):
    """TRIPLET315 checks all permutations. A positive delta favors the right method."""
    return triplet(tuple(tuple(tuple(r[:3]) for r in group) for group in groups))


def contrast(blocks, left, right, metric):
    i = 1 + METRICS.index(metric)
    changes = []
    wins = [0, 0]
    for b in blocks:
        measure(b["groups"])
        for group in b["groups"]:
            idx = [r[0] for r in group]
            a, z = idx.index(left), idx.index(right)
            delta = group[a][i] - group[z][i]
            changes.append(delta)
            wins[int(a > z)] += delta > 0
    return sum(wins), changes.count(0), median(changes), tuple(wins)


if __name__ == "__main__":
    import sys
    for block in project(Path(sys.argv[1]).read_bytes()):
        print(json.dumps(block, separators=(",", ":")))
