"""Offline comparison of two verified, sequential LIVE19 clients per side."""

from cohort_overlap import cache_matched_pair
from decode_rate import decode_rate
from pair_report import client_ns


def _serial(plan, reports, engine):
    by_rid = {report["rid"]: report for report in reports}
    durations = []
    for entry in plan:
        report = by_rid[entry["rid"]]
        timing = client_ns(report, expected=entry)
        durations.append(dict(first_ns=timing["first_content"],
                              finish_ns=report["finish_ns"] - report["start_ns"]))
    first, second = (by_rid[entry["rid"]] for entry in plan)
    pause = second["start_ns"] - first["finish_ns"]
    if pause < 0:
        raise ValueError("clients must finish before the next start in plan order")
    result = dict(clients=durations, pause_ns=pause)
    if engine is not None:
        usage = [[r["prompt_tokens"], r["completion_tokens"]] for r in (first, second)]
        rate = decode_rate(usage, engine)
        result["decode_tokens_s"] = None if rate is None else float(rate)
    return result


def serial_pair_report(plan_a, reports_a, plan_b, reports_b, *, prepared, bind_body,
                       profile_a, profile_b, hits_a=None, hits_b=None,
                       engine_a=None, engine_b=None):
    """Return client durations and B-minus-A differences in plan order.

    Each client starts before headers. Pause covers finish to next start.
    The nested body comparison uses body send as its origin. BOOTTIME marks
    from different windows never enter the same subtraction. Supply engine
    deltas only for the exact isolated group. The optional rate is per
    cumulative decode second and excludes the gap between clients.
    """
    body = cache_matched_pair(plan_a, reports_a, plan_b, reports_b,
                              prepared=prepared, bind_body=bind_body,
                              profile_a=profile_a, profile_b=profile_b,
                              hits_a=hits_a, hits_b=hits_b)
    if len(plan_a) != 2 or body.get("profile", {}).get("mode") != "serial":
        raise ValueError("expected two planned serial clients per window")
    a = _serial(plan_a, reports_a, engine_a)
    b = _serial(plan_b, reports_b, engine_b)
    deltas = [{key: right[key] - left[key] for key in left}
              for left, right in zip(a["clients"], b["clients"])]
    return dict(a=a, b=b, deltas=deltas, pause_delta_ns=b["pause_ns"] - a["pause_ns"],
                body=body)
