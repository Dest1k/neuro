"""Recompute the original CPU timing comparison from relative nanoseconds."""

import csv
import json
import re
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parents[4] / "docs/gb202-proof-worker-20261218"
METRICS = ("read", "seen", "reclaim_end", "verify_end", "ack", "flush")


def read_table(path):
    with path.open(encoding="ascii", newline="") as stream:
        return list(csv.DictReader(stream))


def require(ok, label):
    if not ok:
        raise ValueError(label)


def summarize(rows, scenarios):
    pairs = {}
    totals = {key: 0 for key in ("calls", "accepted", "cancelled", "fatal", "unknown")}
    natural = []
    for row in scenarios:
        for key in totals:
            totals[key] += int(row[key])
        require(
            row["calls"] == row["next"]
            and row["submits"] == row["found"] == row["accepted"] == row["attempts"],
            "settlement",
        )
        require(row["unknown"] == "0" and row["fatal"] == row["errors"], "recovery")
        if row["case"].startswith("natural_"):
            natural.append(row)
    require(len(scenarios) == 54 and len(rows) == len(natural) == 28, "series count")
    for row, trial in zip(rows, natural, strict=True):
        require(
            all(
                row[k] == trial[k] for k in ("case", "index", "mode", "renew", "block")
            ),
            "pair identity",
        )
        x = {k: int(v) for k, v in row.items() if k not in ("case", "proof_sha256")}
        worker = x["mode"]
        stage = row["case"].removeprefix("natural_")
        require(stage in ("build", "verify") and worker in (0, 1), "mode")
        require(re.fullmatch("[0-9a-f]{64}", row["proof_sha256"]), "proof")
        key = (stage, x["index"], x["block"], x["renew"])
        pair = pairs.setdefault(key, {})
        require(worker not in pair, "duplicate")
        require(
            x["entry"]
            <= x["compute_done"]
            <= x["lease_end"]
            <= x["build_start"]
            < x["build_end"]
            <= x["verify_start"]
            < x["verify_end"]
            <= x["ack"]
            <= x["flush"],
            "completion",
        )
        require(x["write_start"] <= 0 <= x["read"] <= x["seen"] <= x["ack"], "control")
        begin, end = x[stage + "_start"], x[stage + "_end"]
        require(begin <= x["write_start"] <= 0 <= end, "wrong stage")
        require((begin <= x["read"] <= x["seen"] <= end) == bool(worker), "overlap")
        require(x["lease_end"] <= x["reclaim_end"] <= x["ack"], "reclaim")
        if x["reclaim_end"] < x["write_start"]:
            require(worker and x["index"] == 1 and not x["renew"], "early release")
        else:
            require(
                x["seen"] <= x["reclaim_end"]
                and (x["reclaim_end"] <= end) == bool(worker),
                "release order",
            )
        pair[worker] = (row["proof_sha256"], x)
    fresh = []
    for pair in pairs.values():
        require(set(pair) == {0, 1} and pair[0][0] == pair[1][0], "unpaired proofs")
        a, b = pair[0][1], pair[1][1]
        if min(a["reclaim_end"], b["reclaim_end"]) >= 0:
            fresh.append((a, b))
    require(len(pairs) == 14 and len(fresh) == 10, "eligibility")
    report = {"original": totals, "pairs": len(pairs), "eligible": len(fresh)}
    # All selected worker samples reclaim while the proof is outstanding.
    # This decomposition is meaningful only on that subset.
    workers = [b for _, b in fresh]
    spans = [b["ack"] - b["reclaim_end"] for b in workers]
    waits = [b["verify_end"] - b["reclaim_end"] for b in workers]
    require(all(0 <= wait <= span for wait, span in zip(waits, spans)) and sum(spans) > 0,
            "proof overlap")
    report["after_reclaim"] = {
        "wait_for_verdict_ns": median(waits),
        "verdict_to_ack_ns": median(b["ack"] - b["verify_end"] for b in workers),
        "ack_to_flush_ns": median(b["flush"] - b["ack"] for b in workers),
        "first_verdict_ns": min(b["verify_end"] for b in workers),
        "wait_share": sum(waits) / sum(spans),
    }
    for k in METRICS:
        base = [a[k] for a, b in fresh]
        worker = [b[k] for a, b in fresh]
        diff = [b[k] - a[k] for a, b in fresh]
        report[k] = {
            "base_ns": median(base),
            "worker_ns": median(worker),
            "delta_ns": median(diff),
            "faster": sum(d < 0 for d in diff),
            "minimum_ns": min(base + worker),
            "min_delta_ns": min(diff),
            "max_delta_ns": max(diff),
        }
    return report


if __name__ == "__main__":
    print(
        json.dumps(
            summarize(
                read_table(DATA / "measurements.csv"),
                read_table(DATA / "scenarios.csv"),
            ),
            indent=2,
        )
    )
