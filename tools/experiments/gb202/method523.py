# SPDX-License-Identifier: MIT
"""Offline matched C/C and C/OBS series without outlier removal or token ITL."""
import math
import statistics

N = 20
METRICS = ("admission_ns", "ttfc_ns", "full_ns", "gap_p95_ns", "gap_max_ns", "delivered_tps")


def percentile(values, percent=95):
    values = sorted(values)
    return values[max(0, math.ceil(percent * len(values) / 100) - 1)]


def _number(value, *, positive=False):
    return (type(value) in (int, float) and math.isfinite(value)
            and (value > 0 if positive else value >= 0))


def _record(row):
    if type(row) is not dict:
        raise ValueError("record")
    for key in ("error", "completed", "cached_tokens", "order", "recipe_digest",
                "payload_digest", "completion_tokens"):
        if key not in row:
            raise ValueError(key)
    if type(row["completed"]) is not bool or type(row["error"]) not in (type(None), str):
        raise ValueError("completion or error")
    if row["cached_tokens"] is not None and (type(row["cached_tokens"]) is not int
                                             or row["cached_tokens"] < 0):
        raise ValueError("cached_tokens")
    if (type(row["recipe_digest"]) is not str or not row["recipe_digest"]
            or type(row["payload_digest"]) is not str or not row["payload_digest"]
            or type(row["completion_tokens"]) is not int or row["completion_tokens"] <= 0):
        raise ValueError("plan")
    if row["order"] not in ("AB", "BA"):
        raise ValueError("order")
    for key in ("admission_ns", "ttfc_ns", "full_ns", "delivered_tps"):
        if not _number(row[key], positive=key != "admission_ns"):
            raise ValueError(key)
    gaps = row["gaps"]
    if type(gaps) is not list or not gaps or not all(_number(value) for value in gaps):
        raise ValueError("gaps")
    result = dict(row)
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
        "errors": sum(row["error"] is not None for row in records),
        "incomplete": sum(not row["completed"] for row in records),
    }


def _paired(control, treatment, key):
    ratios = []
    for left, right in zip(control, treatment):
        denominator = left[key]
        if denominator == 0:
            ratios.append(1.0 if right[key] == 0 else None)
        else:
            ratios.append(right[key] / denominator)
    valid = [value for value in ratios if value is not None]
    return {
        "median_ratio": statistics.median(valid) if len(valid) == len(ratios) else None,
        "min_ratio": min(valid) if valid else None,
        "max_ratio": max(valid) if valid else None,
        "median_delta": statistics.median(right[key] - left[key]
                                         for left, right in zip(control, treatment)),
        "incomplete_ratios": len(ratios) - len(valid),
    }


def compare(control, treatment, *, min_rate_ratio=0.97, max_latency_ratio=1.05):
    """Compare exactly 20 indexed pairs, preserving every value and error."""
    if type(control) is not list or type(treatment) is not list or len(control) != N or len(treatment) != N:
        raise ValueError("expected 20 measurements per arm")
    if not (_number(min_rate_ratio, positive=True) and _number(max_latency_ratio, positive=True)):
        raise ValueError("threshold")
    c, t = [_record(row) for row in control], [_record(row) for row in treatment]
    for index, (left, right) in enumerate(zip(c, t)):
        if left["order"] != right["order"]:
            raise ValueError(f"order mismatch at {index}")
        for key in ("cached_tokens", "recipe_digest", "payload_digest", "completion_tokens"):
            if left[key] != right[key]:
                raise ValueError(f"unmatched {key} at {index}")
    orders = [row["order"] for row in c]
    if orders.count("AB") != N // 2 or orders.count("BA") != N // 2:
        raise ValueError("AB/BA order must be balanced")
    paired = {key: _paired(c, t, key) for key in METRICS}
    failed = [key for key, row in paired.items()
              if row["median_ratio"] is None
              or (row["median_ratio"] < min_rate_ratio if key == "delivered_tps"
                  else row["median_ratio"] > max_latency_ratio)]
    errors = sum(row["error"] is not None or not row["completed"] for row in c + t)
    return {
        "schema": "method523.series.v1",
        "samples_per_arm": N,
        "orders": {"AB": orders.count("AB"), "BA": orders.count("BA")},
        "arms": {"control": _arm(c), "treatment": _arm(t)},
        "paired": paired,
        "quality": {
            "passed": not failed and errors == 0,
            "failed_metrics": failed + (["errors"] if errors else []),
            "errors_or_incomplete": errors,
            "outliers_removed": False,
            "individual_itl": False,
        },
    }
