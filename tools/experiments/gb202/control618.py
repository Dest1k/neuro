# SPDX-License-Identifier: MIT
"""Preregistered two-block C/C control, composed from ORDER535 and CC548."""
import order535
import cc548

ORDER = "C0_then_C1"
N = 20
SETTLE_NS = 1_350_000_000
CACHED_TOKENS = 256


def _contract(first, warmup, block0, block1):
    if type(block0) is not list or type(block1) is not list:
        raise ValueError("block list")
    if len(block0) != N or len(block1) != N:
        raise ValueError("expected exactly 20 measurements per block")
    rows = [first, warmup] + block0 + block1
    if any(type(row) is not dict for row in rows):
        raise ValueError("record")
    load_id = first.get("load_id")
    if type(load_id) is not str or not load_id.strip():
        raise ValueError("load_id")
    for index, row in enumerate(rows):
        if type(row.get("sequence")) is not int or row["sequence"] != index:
            raise ValueError("noncontiguous sequence")
        if row.get("load_id") != load_id:
            raise ValueError("one C load required")
    if first.get("settle_ns") is not None:
        raise ValueError("first settling gap must be null")
    for row in rows[1:]:
        gap = row.get("settle_ns")
        if type(gap) is not int or gap < SETTLE_NS:
            raise ValueError("settling gap below 1.35 seconds")
    if type(first.get("cached_tokens")) is not int or first["cached_tokens"] != 0:
        raise ValueError("cold first cache must be zero")
    for row in [warmup] + block0 + block1:
        if type(row.get("cached_tokens")) is not int or row["cached_tokens"] != CACHED_TOKENS:
            raise ValueError("actual cached tokens must equal 256")
    for key in ("payload_digest", "recipe_digest", "completion_tokens", "input_tokens"):
        if any(row.get(key) != first.get(key) for row in rows[1:]):
            raise ValueError(f"unmatched {key}")
    rids = [row.get("rid") for row in rows]
    if (any(type(rid) is not str or not rid for rid in rids)
            or len(set(rids)) != len(rids)):
        raise ValueError("unique RID required for all 42 requests")
    return load_id, rows


def compare_blocks(first, warmup, block0, block1):
    """Check one-load C0/C1 blocks without dropping any request or observation."""
    load_id, rows = _contract(first, warmup, block0, block1)
    context_rows = [order535._record(first, ORDER, "first"),
                    order535._record(warmup, ORDER, "warmup")]
    comparison = order535.compare_fixed(block0, block1, order=ORDER)
    within = {"C0": cc548.compare_control(block0),
              "C1": cc548.compare_control(block1)}
    context_errors = sum(row["error"] is not None or not row["completed"]
                         for row in context_rows)
    failed = ["blocks:" + key for key in comparison["quality"]["failed_metrics"]]
    for label, result in within.items():
        failed.extend(label + ":" + key for key in result["quality"]["failed_metrics"])
    if context_errors:
        failed.append("context_errors")
    errors = comparison["quality"]["errors_or_incomplete"] + context_errors
    passed = not failed and not errors
    return {
        "schema": "control618.blocks.v1",
        "load_id": load_id,
        "physical_order": ORDER,
        "request_total": len(rows),
        "samples_per_block": N,
        "settling_gap": {"min_ns": SETTLE_NS, "outside_request_timer": True},
        "cache": {"cold_first": 0, "required_actual_tokens": CACHED_TOKENS},
        "context": {"first": order535._arm([context_rows[0]]),
                    "warmup": order535._arm([context_rows[1]])},
        "block_comparison": comparison,
        "within_blocks": within,
        "quality": {
            "passed": passed,
            "failed_metrics": failed,
            "errors_or_incomplete": errors,
            "outliers_removed": False,
            "individual_itl": False,
            "fixed_order_limit": "early/late drift and block effects remain confounded",
            "causal_attribution": ("not established by a C-only control" if passed else
                                   "blocked until the C control is understood"),
        },
    }
