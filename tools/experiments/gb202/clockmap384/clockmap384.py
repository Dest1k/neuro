# SPDX-License-Identifier: MIT
"""Check passive iteration evidence already expressed in CLOCK_BOOTTIME. No I/O."""


def assess_boottime(*, source_ns, iteration_ns, arrival_ns, content_ns,
                    stop_ns, now_ns, ttl_ns, previous_source_ns=None,
                    previous_iteration_ns=None):
    required = {
        "source_ns": source_ns,
        "iteration_ns": iteration_ns,
        "arrival_ns": arrival_ns,
        "content_ns": content_ns,
        "stop_ns": stop_ns,
        "now_ns": now_ns,
        "ttl_ns": ttl_ns,
    }
    if any(value is None for value in required.values()):
        return {"state": "HOLD", "outcome": "no_data"}
    if any(type(value) is not int or value < 0 for value in required.values()):
        return {"state": "HOLD", "outcome": "integrity"}
    if ttl_ns == 0:
        return {"state": "HOLD", "outcome": "integrity"}
    previous = (previous_source_ns, previous_iteration_ns)
    if any(value is not None and (type(value) is not int or value < 0)
           for value in previous):
        return {"state": "HOLD", "outcome": "integrity"}
    if ((previous_source_ns is not None and source_ns < previous_source_ns)
            or (previous_iteration_ns is not None
                and iteration_ns < previous_iteration_ns)):
        return {"state": "HOLD", "outcome": "discontinuity"}
    if not iteration_ns <= source_ns <= arrival_ns <= now_ns:
        return {"state": "HOLD", "outcome": "integrity"}

    expires_ns = min(source_ns, iteration_ns) + ttl_ns
    if now_ns >= expires_ns:
        return {"state": "HOLD", "outcome": "expired"}
    if iteration_ns <= content_ns:
        return {"state": "HOLD", "outcome": "stale-iteration"}
    if now_ns >= stop_ns:
        return {"state": "HOLD", "outcome": "stop-expired"}
    if stop_ns >= expires_ns:
        return {"state": "HOLD", "outcome": "stop-uncovered"}
    return {
        "state": "HOLD",
        "outcome": "covered",
        "delivery_ns": arrival_ns - source_ns,
        "frontend_lag_ns": source_ns - iteration_ns,
        "expires_ns": expires_ns,
        "stop_margin_ns": expires_ns - stop_ns,
    }
