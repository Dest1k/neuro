# SPDX-License-Identifier: MIT
"""Deterministic fixed-order C/C and C/OBS comparison without outlier removal."""
import math
import statistics

from method523 import percentile

N = 20
METRICS = ("admission_ns", "ttfc_ns", "full_ns", "full_tps", "after_first_tps",
           "gap_p95_ns", "gap_max_ns")
RATE_METRICS = {"full_tps", "after_first_tps"}
ORDERS = {"OBS_then_C", "C0_then_C1"}


def _number(value, positive=False):
    return (type(value) in (int, float) and math.isfinite(value)
            and (value > 0 if positive else value >= 0))


def _record(row, order, phase):
    if type(row) is not dict:
        raise ValueError("record")
    required = {"phase", "physical_order", "rid", "cached_tokens", "payload_digest",
                "recipe_digest", "completion_tokens", "input_tokens", "admission_ns",
                "ttfc_ns", "full_ns", "gaps", "error", "completed"}
    if not required <= set(row):
        raise ValueError("missing field")
    if row["phase"] != phase or row["physical_order"] != order:
        raise ValueError("fixed order or phase")
    if type(row["rid"]) is not str or not row["rid"]:
        raise ValueError("rid")
    if type(row["cached_tokens"]) is not int or row["cached_tokens"] < 0:
        raise ValueError("cached_tokens")
    if (type(row["payload_digest"]) is not str or not row["payload_digest"]
            or type(row["recipe_digest"]) is not str or not row["recipe_digest"]
            or row["completion_tokens"] != 192 or type(row["completion_tokens"]) is not int
            or row["input_tokens"] != 371 or type(row["input_tokens"]) is not int):
        raise ValueError("fixed payload")
    if (type(row["completed"]) is not bool
            or type(row["error"]) not in (type(None), str)):
        raise ValueError("completion")
    for key in ("admission_ns", "ttfc_ns", "full_ns"):
        if not _number(row[key], positive=key != "admission_ns"):
            raise ValueError(key)
    if row["full_ns"] <= row["ttfc_ns"]:
        raise ValueError("full_ns must include time after first text")
    gaps = row["gaps"]
    if type(gaps) is not list or not gaps or not all(_number(value) for value in gaps):
        raise ValueError("gaps")
    result = dict(row)
    result["after_first_ns"] = row["full_ns"] - row["ttfc_ns"]
    result["full_tps"] = row["completion_tokens"] * 10**9 / row["full_ns"]
    result["after_first_tps"] = row["completion_tokens"] * 10**9 / result["after_first_ns"]
    result["gap_p95_ns"] = percentile(gaps)
    result["gap_max_ns"] = max(gaps)
    return result


def _arm(records):
    return {
        "samples": len(records),
        "median": {key: statistics.median(row[key] for row in records)
                   for key in METRICS},
        "gaps": {
            "median_ns": statistics.median(value for row in records for value in row["gaps"]),
            "p95_ns": percentile([value for row in records for value in row["gaps"]]),
            "worst_ns": max(value for row in records for value in row["gaps"]),
        },
        "cached_tokens": {
            "min": min(row["cached_tokens"] for row in records),
            "max": max(row["cached_tokens"] for row in records),
            "unique": len({row["cached_tokens"] for row in records}),
        },
        "errors": sum(row["error"] is not None for row in records),
        "incomplete": sum(not row["completed"] for row in records),
    }


def _paired(control, treatment, key):
    ratios = []
    for left, right in zip(control, treatment):
        if left[key] == 0:
            ratios.append(1.0 if right[key] == 0 else None)
        else:
            ratios.append(right[key] / left[key])
    valid = [value for value in ratios if value is not None]
    return {
        "median_ratio": statistics.median(valid) if len(valid) == len(ratios) else None,
        "min_ratio": min(valid) if valid else None,
        "max_ratio": max(valid) if valid else None,
        "median_delta": statistics.median(right[key] - left[key]
                                         for left, right in zip(control, treatment)),
        "incomplete_ratios": len(ratios) - len(valid),
    }


def _issues(paired, errors):
    failed = [key for key, row in paired.items()
              if row["median_ratio"] is None
              or (row["median_ratio"] < 0.97 if key in RATE_METRICS
                  else row["median_ratio"] > 1.05)]
    return failed + (["errors"] if errors else [])


def _check_pair(left, right, index):
    for key in ("cached_tokens", "payload_digest", "recipe_digest", "completion_tokens", "input_tokens"):
        if left[key] != right[key]:
            raise ValueError(f"unmatched {key} at {index}")


def compare_fixed(control, treatment, *, order="OBS_then_C", first=(), warmup=(), extra_control=()):
    """Compare 20 fixed-order pairs; optional first/warmup and 20 more C stay visible."""
    if order not in ORDERS:
        raise ValueError("unsupported physical order")
    if type(control) is not list or type(treatment) is not list or len(control) != N or len(treatment) != N:
        raise ValueError("expected 20 measurements per arm")
    c = [_record(row, order, "measured") for row in control]
    t = [_record(row, order, "measured") for row in treatment]
    for index, (left, right) in enumerate(zip(c, t)):
        _check_pair(left, right, index)
    contexts = {}
    context_errors = 0
    for phase, rows in (("first", first), ("warmup", warmup)):
        if not rows:
            continue
        if type(rows) is not list or len(rows) != 2:
            raise ValueError(f"{phase} needs one row per arm")
        rows = [_record(row, order, phase) for row in rows]
        _check_pair(*rows, phase)
        contexts[phase] = {"control": _arm([rows[0]]), "treatment": _arm([rows[1]])}
        context_errors += sum(row["error"] is not None or not row["completed"] for row in rows)
    extra = []
    if extra_control:
        if type(extra_control) is not list or len(extra_control) != N:
            raise ValueError("extra control must contain 20 measurements")
        extra = [_record(row, order, "measured") for row in extra_control]
    rids = [row["rid"] for row in c + t + extra]
    for rows in (first, warmup):
        if rows:
            rids.extend(row["rid"] for row in rows)
    if len(rids) != len(set(rids)):
        raise ValueError("RID must be unique per request")
    paired = {key: _paired(c, t, key) for key in METRICS}
    errors = sum(row["error"] is not None or not row["completed"] for row in c + t)
    failed = _issues(paired, errors + context_errors)
    extra_failed = []
    extra_errors = 0
    diagnostics = None
    if extra:
        extra_paired = {key: _paired(c, extra, key) for key in METRICS}
        extra_errors = sum(row["error"] is not None or not row["completed"] for row in extra)
        extra_failed = _issues(extra_paired, extra_errors)
        diagnostics = {
            "extra_control": _arm(extra),
            "expanded_control": _arm(c + extra),
            "paired_extra_vs_initial": extra_paired,
            "failed_metrics": extra_failed,
        }
    passed = not failed and not extra_failed and not context_errors
    return {
        "schema": "order535.fixed.v1",
        "physical_order": order,
        "samples_per_arm": N,
        "control_samples_total": N + len(extra),
        "arms": {"control": _arm(c), "treatment": _arm(t)},
        "paired": paired,
        "context": contexts,
        "extra_control": diagnostics,
        "quality": {
            "passed": passed,
            "failed_metrics": failed + (["extra_control"] if extra_failed else []),
            "errors_or_incomplete": errors + context_errors + extra_errors,
            "outliers_removed": False,
            "individual_itl": False,
            "next_step": ("one controlled joint trial; not final acceptance" if passed else
                          "repeat or extend C/C to 40 and inspect cold start, cache, order and transport before OBS attribution"),
        },
    }
