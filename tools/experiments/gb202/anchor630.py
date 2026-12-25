# SPDX-License-Identifier: MIT
"""Directed 2→3 and adjacent diagnostics for original export544 L611 rows."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import order535

SCHEMA = "export544.v1"
ORDER = "OBS_then_C"
POSITIONS = tuple(range(2, 22))
METRICS = order535.METRICS


def _pair(left, right):
    order535._check_pair(left, right, left["position"])
    paired = {key: order535._paired([left], [right], key) for key in METRICS}
    errors = sum(row["error"] is not None or not row["completed"]
                 for row in (left, right))
    return {
        "from": left["position"],
        "to": right["position"],
        "ratios": {key: row["median_ratio"] for key, row in paired.items()},
        "deltas": {key: row["median_delta"] for key, row in paired.items()},
        "failed_metrics": order535._issues(paired, errors),
    }


def analyze_anchor(left, right):
    """Analyze only a real 2→3 pair from a partial new run, without inventing 19."""
    rows = [order535._record(left, ORDER, "measured"),
            order535._record(right, ORDER, "measured")]
    if [row["position"] for row in rows] != [2, 3]:
        raise ValueError("expected exactly positions 2 and 3")
    return {
        "schema": "anchor630.pair.v1",
        "physical_order": ORDER,
        "direction": "next/current",
        "pair": _pair(*rows),
        "interpretation": {
            "single_sequential_pair": True,
            "independent_replication": False,
            "outliers_removed": False,
            "causal_attribution": False,
            "timing_ratio_above": 1.05,
            "rate_ratio_below": 0.97,
        },
    }


def _summary(left, right, errors):
    paired = {key: order535._paired(left, right, key) for key in METRICS}
    return {"paired": paired, "failed_metrics": order535._issues(paired, errors)}


def _section(pairs, errors):
    return {
        "pairs": [_pair(left, right) for left, right in pairs],
        **_summary([left for left, _ in pairs], [right for _, right in pairs], errors),
    }


def _arm(rows):
    if type(rows) is not list or len(rows) != 20:
        raise ValueError("expected 20 measured positions")
    normalized = [order535._record(row, ORDER, "measured") for row in rows]
    if [row["position"] for row in normalized] != list(POSITIONS):
        raise ValueError("expected contiguous positions 2 through 21")
    if len({row["rid"] for row in normalized}) != 20:
        raise ValueError("duplicate position alias")
    errors = sum(row["error"] is not None or not row["completed"] for row in normalized)
    adjacent_pairs = list(zip(normalized, normalized[1:]))
    nonoverlap_pairs = list(zip(normalized[0::2], normalized[1::2]))
    return {
        "samples": 20,
        "errors_or_incomplete": errors,
        "anchor_2_to_3": _pair(normalized[0], normalized[1]),
        "adjacent": {
            "direction": "next/current",
            "pair_count": 19,
            "overlapping": True,
            "independent_pairs_claimed": False,
            **_section(adjacent_pairs, errors),
        },
        "nonoverlapping": {
            "direction": "next/current",
            "pair_count": 10,
            "pair_starts": list(range(2, 22, 2)),
            "nonoverlapping": True,
            "independent_pairs_claimed": False,
            **_section(nonoverlap_pairs, errors),
        },
    }


def analyze(exported):
    """Preserve all 19 dependent adjacent pairs and ten separate nonoverlap pairs."""
    if (type(exported) is not dict or exported.get("schema") != SCHEMA
            or exported.get("physical_order") != ORDER):
        raise ValueError("expected original OBS_then_C export544")
    if (exported.get("analysis_ready") is not True
            or exported.get("outliers_removed") is not False
            or exported.get("individual_itl") is not False
            or exported.get("causal_attribution") is not False):
        raise ValueError("export is not analysis ready")
    return {
        "schema": "anchor630.adjacent.v1",
        "task": "NEURO-ANCHOR630-20261225",
        "source_event": "ASTRA-KIMI-NEURO-ANCHOR630-20261225-R1",
        "physical_order": ORDER,
        "positions": list(POSITIONS),
        "metrics": list(METRICS),
        "arms": {"C": _arm(exported.get("control")),
                 "OBS": _arm(exported.get("treatment"))},
        "interpretation": {
            "descriptive_sequential_diagnostic": True,
            "adjacent_pairs_are_independent": False,
            "nonoverlap_proves_independence": False,
            "outliers_removed": False,
            "individual_itl": False,
            "causal_attribution": False,
            "timing_ratio_above": 1.05,
            "rate_ratio_below": 0.97,
            "thresholds_revised": False,
        },
    }


def analyze_bytes(raw):
    """Bind the derived output to the exact anonymized export bytes."""
    result = analyze(json.loads(raw))
    result["source"] = {"schema": SCHEMA, "sha256": sha256(raw).hexdigest()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = analyze_bytes(args.input.read_bytes())
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
