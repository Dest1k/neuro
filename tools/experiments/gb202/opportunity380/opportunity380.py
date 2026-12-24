# SPDX-License-Identifier: MIT
"""Bounded visibility opportunity for two first-content streams."""

_REQUIRED_ENGINE_GPU = (
    "fresh operation and engine_generation",
    "gateway registry revision, isolated demand_clear and ordered cohort",
    "live engine generation with running>0, waiting=0, ctx_requests=ctx_tokens=0, "
    "kv_permille<950 and pressure_clear",
    "independent stop_by_ns, rollback and thermal/memory protection",
    "actual content-first per-rank coverage and no dummy",
)


def _unknown(reason, **details):
    result = dict(details)
    result.update(status="unknown", reason=reason,
                  admission="external-required", execution_proven=False,
                  pool_accepted_work=None, required_engine_gpu=_REQUIRED_ENGINE_GPU)
    return result


def assess_opportunity(streams, *, now_ns, stop_by_ns, observed_at_ns,
                       expires_ns, error_ns=0, clock_id):
    if len(streams) != 2 or type(error_ns) is not int or error_ns < 0:
        return _unknown("invalid-input")
    for stream in streams:
        if stream["content_first"] is not True:
            return _unknown("content-unproven")
        if stream["clock_id"] != clock_id:
            return _unknown("clock-mismatch")
        if stream["generation"] != 1:
            return _unknown("generation-mismatch")
        if not stream["start_ns"] < stream["first_text_ns"] < stream["end_ns"]:
            return _unknown("incomplete-coverage")
    if len({stream["signature"] for stream in streams}) != 1:
        return _unknown("identity-mismatch")
    if len({stream["trace_id"] for stream in streams}) != 1:
        return _unknown("identity-mismatch")
    if not (type(now_ns) is int and type(stop_by_ns) is int
            and type(observed_at_ns) is int and type(expires_ns) is int
            and observed_at_ns <= now_ns < stop_by_ns < expires_ns):
        return _unknown("stale-evidence")

    last_first = max(stream["first_text_ns"] for stream in streams)
    if last_first > now_ns:
        return _unknown("inconsistent-time")
    earliest_end = min(stream["end_ns"] for stream in streams)
    deadline = min(earliest_end, stop_by_ns)
    start = max(last_first, now_ns)
    lower_ns = (deadline - error_ns) - (start + error_ns)
    upper_ns = (deadline + error_ns) - max(0, start - error_ns)
    common = dict(last_first_content_ns=last_first,
                  earliest_end_ns=earliest_end, deadline_ns=deadline,
                  lower_ns=lower_ns, upper_ns=upper_ns,
                  admission="external-required", execution_proven=False,
                  pool_accepted_work=None, required_engine_gpu=_REQUIRED_ENGINE_GPU)
    if lower_ns > 0:
        return dict(status="opportunity", reason=None,
                    window_ns=(start + error_ns, deadline - error_ns), **common)
    if upper_ns == 0:
        return dict(status="no-opportunity", reason="no-positive-window", **common)
    return _unknown("uncertain-window", **common)
