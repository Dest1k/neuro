# SPDX-License-Identifier: MIT
"""Within-load C control: adjacent pairs and fixed-index early/late drift."""
import order535

N = 20


def compare_control(rows):
    """Use every one of 20 existing C rows; second/first and late/early ratios."""
    if type(rows) is not list or len(rows) != N:
        raise ValueError("expected exactly 20 control rows")
    normalized = []
    for row in rows:
        if type(row) is not dict or row.get("physical_order") not in order535.ORDERS:
            raise ValueError("physical order")
        normalized.append(order535._record(row, row["physical_order"], "measured"))
    rids = [row["rid"] for row in normalized]
    if len(rids) != len(set(rids)):
        raise ValueError("duplicate RID")
    adjacent = {key: order535._paired(normalized[0::2], normalized[1::2], key)
                for key in order535.METRICS}
    drift = {key: order535._paired(normalized[:10], normalized[10:], key)
             for key in order535.METRICS}
    for pairs in ((normalized[0::2], normalized[1::2]),
                  (normalized[:10], normalized[10:])):
        for index, (left, right) in enumerate(zip(*pairs)):
            order535._check_pair(left, right, index)
    errors = sum(row["error"] is not None or not row["completed"] for row in normalized)
    failed = ["adjacent:" + key for key in order535._issues(
        {key: adjacent[key] for key in order535.METRICS}, 0)]
    failed += ["drift:" + key for key in order535._issues(
        {key: drift[key] for key in order535.METRICS}, 0)]
    if errors:
        failed.append("errors")
    return {
        "schema": "cc548.control.v1",
        "physical_order": normalized[0]["physical_order"],
        "samples": N,
        "adjacent_pairs": 10,
        "drift_pairs": 10,
        "arm": order535._arm(normalized),
        "adjacent": adjacent,
        "drift": drift,
        "cache_consistency": "verified for every adjacent and half-drift pair",
        "quality": {
            "passed": not failed,
            "failed_metrics": failed,
            "errors_or_incomplete": errors,
            "outliers_removed": False,
            "individual_itl": False,
            "power": "10 adjacent pairs and 10 fixed-index half-drift pairs; no small-effect, p99, capacity or causal claim",
        },
    }
