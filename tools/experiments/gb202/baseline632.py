# SPDX-License-Identifier: MIT
"""Paired L611 admission, visible-gap, duration and within-arm drift analysis."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import cc548
import order535

ORDER = "OBS_then_C"
POSITIONS = list(range(2, 22))
ADMISSION_PARTS = ("continue_ns", "interim_to_intent_ns", "intent_to_body_ns", "send_ns")
ADMISSION_OUTER = ("admission_ns", "continue_ns", "permission_ns", "send_ns")
DELTA_METRICS = (
    "first_gap_ns", "later_gaps_ns", "visible_generation_ns", "other_full_ns",
    "full_ns", "worst_gap_ns", "worst_without_first_ns", "admission_ns",
    "total_from_start_ns",
)


def _paired(control, observed, key):
    result = order535._paired(control, observed, key)
    deltas = [right[key] - left[key] for left, right in zip(control, observed)]
    result.update(mean_delta_ns=sum(deltas) / len(deltas), sum_delta_ns=sum(deltas),
                  longer=sum(value > 0 for value in deltas))
    return result


def _delta_summary(values):
    return {"median_delta_ns": median(values), "mean_delta_ns": sum(values) / len(values),
            "sum_delta_ns": sum(values), "min_delta_ns": min(values),
            "max_delta_ns": max(values)}


def _arms(exported):
    if (type(exported) is not dict or exported.get("schema") != "export544.v1"
            or exported.get("physical_order") != ORDER
            or exported.get("analysis_ready") is not True
            or exported.get("outliers_removed") is not False
            or exported.get("individual_itl") is not False
            or exported.get("causal_attribution") is not False):
        raise ValueError("expected analysis-ready original export544")
    result = {}
    for name, key in (("C", "control"), ("OBS", "treatment")):
        rows = exported.get(key)
        if type(rows) is not list or len(rows) != 20:
            raise ValueError("expected 20 measured rows")
        rows = [order535._record(row, ORDER, "measured") for row in rows]
        if [row["position"] for row in rows] != POSITIONS:
            raise ValueError("expected positions 2 through 21")
        result[name] = rows
    for control, observed in zip(result["C"], result["OBS"]):
        order535._check_pair(control, observed, control["position"])
    return result


def _admission(arms, published):
    try:
        paired = published["data"]["paired"]
    except (KeyError, TypeError):
        raise ValueError("missing admission617 paired data") from None
    for key in ADMISSION_OUTER:
        actual = _paired(arms["C"], arms["OBS"], key)
        fields = (("median_ratio", "median_ratio"),
                  ("median_delta_ns", "median_delta"), ("mean_delta_ns", "mean_delta_ns"),
                  ("sum_delta_ns", "sum_delta_ns"), ("longer", "longer"))
        if key not in paired or any(paired[key].get(public) != actual[internal]
                                    for public, internal in fields):
            raise ValueError("admission617 does not match export544")
    if any(key not in paired for key in ADMISSION_PARTS):
        raise ValueError("missing admission components")
    admission_sum = paired["admission_ns"]["sum_delta_ns"]
    component_sum = sum(paired[key]["sum_delta_ns"] for key in ADMISSION_PARTS)
    permission_sum = paired["permission_ns"]["sum_delta_ns"]
    permission_parts = sum(paired[key]["sum_delta_ns"]
                           for key in ("interim_to_intent_ns", "intent_to_body_ns"))
    if admission_sum != component_sum or permission_sum != permission_parts:
        raise ValueError("admission component sum mismatch")
    return {
        "orientation": "OBS minus C; OBS/C ratios",
        "paired": paired,
        "components": list(ADMISSION_PARTS),
        "permission_is_overlapping_subtotal": True,
        "sum_delta_identity": True,
        "component_medians_additive": False,
        "per_position_internal_components_available": False,
        "causal_logger_cost": None,
    }


def _visible_row(row):
    gaps = row["gaps"]
    if len(gaps) < 2:
        raise ValueError("need first and subsequent visible gaps")
    generation = sum(gaps)
    if row.get("generation_ns") != generation:
        raise ValueError("visible generation mismatch")
    full = row["full_ns"]
    if full < generation:
        raise ValueError("full time excludes visible generation")
    if row.get("total_ns") != full:
        raise ValueError("total/full boundary mismatch")
    total = row.get("total_from_start_ns")
    if total != row["admission_ns"] + full:
        raise ValueError("admission/full/total mismatch")
    return {
        "first_gap_ns": gaps[0],
        "later_gaps_ns": sum(gaps[1:]),
        "visible_generation_ns": generation,
        "other_full_ns": full - generation,
        "full_ns": full,
        "worst_gap_ns": max(gaps),
        "worst_without_first_ns": max(gaps[1:]),
        "admission_ns": row["admission_ns"],
        "total_from_start_ns": total,
    }


def _visible_pairs(arms):
    rows = []
    for control, observed in zip(arms["C"], arms["OBS"]):
        c, o = _visible_row(control), _visible_row(observed)
        deltas = {key: o[key] - c[key] for key in DELTA_METRICS}
        deltas["first_to_worst_effect_ns"] = (
            deltas["worst_gap_ns"] - deltas["worst_without_first_ns"])
        if deltas["visible_generation_ns"] != deltas["first_gap_ns"] + deltas["later_gaps_ns"]:
            raise ValueError("visible gap identity")
        if deltas["full_ns"] != deltas["visible_generation_ns"] + deltas["other_full_ns"]:
            raise ValueError("full duration identity")
        if deltas["total_from_start_ns"] != deltas["admission_ns"] + deltas["full_ns"]:
            raise ValueError("total duration identity")
        c_first_max = c["first_gap_ns"] == c["worst_gap_ns"]
        o_first_max = o["first_gap_ns"] == o["worst_gap_ns"]
        category = ("both" if c_first_max and o_first_max else
                    "OBS_only" if o_first_max else "C_only" if c_first_max else "neither")
        rows.append({"position": control["position"], "delta_ns": deltas,
                     "first_max_category": category,
                     "first_max_ties": {
                         "C": sum(value == c["worst_gap_ns"] for value in control["gaps"]) - 1,
                         "OBS": sum(value == o["worst_gap_ns"] for value in observed["gaps"]) - 1,
                     }})
    return rows


def _visible_summary(arms, rows):
    c_rows = [_visible_row(row) for row in arms["C"]]
    o_rows = [_visible_row(row) for row in arms["OBS"]]
    paired = {key: _paired(c_rows, o_rows, key) for key in DELTA_METRICS}
    sums = {key: paired[key]["sum_delta_ns"] for key in DELTA_METRICS}
    if (sums["visible_generation_ns"] != sums["first_gap_ns"] + sums["later_gaps_ns"]
            or sums["full_ns"] != sums["visible_generation_ns"] + sums["other_full_ns"]
            or sums["total_from_start_ns"] != sums["admission_ns"] + sums["full_ns"]):
        raise ValueError("paired sum identity")
    categories = {name: sum(row["first_max_category"] == name for row in rows)
                  for name in ("both", "OBS_only", "C_only", "neither")}
    effect = [row["delta_ns"]["first_to_worst_effect_ns"] for row in rows]
    return {
        "paired": paired,
        "sum_identities_hold": True,
        "first_max_categories": categories,
        "first_max_ties": {arm: sum(row["first_max_ties"][arm] for row in rows)
                           for arm in ("C", "OBS")},
        "first_to_worst_effect": _delta_summary(effect),
        "first_to_worst_is_arithmetic_not_causal": True,
    }


def _drift(rows):
    result = cc548.compare_control(rows)
    return {
        "direction": "positions 12-21 divided by positions 2-11",
        "pair_count": result["drift_pairs"],
        "paired": result["drift"],
        "failed_metrics": [key for key in result["quality"]["failed_metrics"]
                           if key.startswith("drift:")],
        "errors_or_incomplete": result["quality"]["errors_or_incomplete"],
        "fixed_order_causal_limit": result["quality"]["power"],
    }


def analyze(exported, admission):
    """Decompose original matched L611 pairs without adding a causal estimator."""
    arms = _arms(exported)
    pairs = _visible_pairs(arms)
    return {
        "schema": "baseline632.paired.v1",
        "task": "NEURO-BASELINE632-20261225",
        "source_event": "ASTRA-KIMI-NEURO-BASELINE632-20261225-R1",
        "physical_order": ORDER,
        "pairs": 20,
        "admission": _admission(arms, admission),
        "visible_pairs": pairs,
        "visible_summary": _visible_summary(arms, pairs),
        "drift": {arm: _drift(rows) for arm, rows in arms.items()},
        "interpretation": {
            "paired_deltas_before_medians": True,
            "component_medians_additive": False,
            "first_gap_causal_explanation": False,
            "fixed_order_logger_cost": None,
            "outliers_removed": False,
            "individual_itl": False,
        },
    }


def analyze_bytes(export_raw, admission_raw):
    result = analyze(json.loads(export_raw), json.loads(admission_raw))
    result["sources"] = {
        "export544": {"sha256": sha256(export_raw).hexdigest()},
        "admission617": {"sha256": sha256(admission_raw).hexdigest()},
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("admission", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = analyze_bytes(args.export.read_bytes(), args.admission.read_bytes())
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
