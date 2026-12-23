"""Offline DECODE85 analysis of both published pairs. No causal inference by selection."""

from decimal import Decimal, InvalidOperation


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _seconds(row, key):
    require(type(row.get(key)) is str, "invalid metric encoding")
    try:
        value = Decimal(row[key])
    except (InvalidOperation, KeyError, TypeError):
        raise ValueError("missing or invalid metric") from None
    require(value.is_finite() and value >= 0, "invalid metric")
    return value


def _resume_order(trial):
    worker = trial.get("worker")
    require(type(worker) is dict and type(worker.get("handoff_ns")) is dict,
            "missing worker evidence")
    handoff = worker["handoff_ns"]
    for key in ("settled_to_grant", "grant_to_first", "settled_to_first"):
        require(type(handoff.get(key)) is int and handoff[key] >= 0,
                "invalid worker handoff")
    require(handoff["settled_to_first"]
            == handoff["settled_to_grant"] + handoff["grant_to_first"],
            "inconsistent worker handoff")
    delivered = worker.get("delivery_ns")
    granted = worker.get("resume_grant_ns")
    if delivered is None and granted is None:
        return None
    if (type(delivered) is not int or type(granted) is not int
            or delivered < 0 or granted < delivered):
        raise ValueError("unverified resume order")
    return True


def analyze_pair(document, control_name, trial_name):
    control, trial = document[control_name], document[trial_name]
    for field in ("profile", "checks", "content", "cache", "usage"):
        require(control[field] == trial[field], "unmatched pair")
    require(control["cache"] == 256 and control["usage"] == [371, 192],
        "unexpected published profile")
    for row in (control, trial):
        require(type(row["cache"]) is int and 0 <= row["cache"] <= row["usage"][0],
                "invalid cache")
        require(_seconds(row["engine_delta"], "num_preemptions_total") == 0,
                "preemption confound")
        for key in ("request_decode_time_seconds_count", "request_prefill_time_seconds_count",
                    "request_queue_time_seconds_count", "e2e_request_latency_seconds_count"):
            require(_seconds(row["engine_delta"], key) == 1, "missing request metric")
    decode = "request_decode_time_seconds_sum"
    prefill = "request_prefill_time_seconds_sum"
    queue = "request_queue_time_seconds_sum"
    elapsed = "e2e_request_latency_seconds_sum"
    for row in (control, trial):
        direct = _seconds(row["engine_delta"], decode)
        aggregate = _seconds(row["engine_delta"], "inter_token_latency_seconds_sum")
        require(abs(direct - aggregate) <= Decimal("0.000000001"), "inconsistent decode metric")
    result = dict(
        control=control_name,
        trial=trial_name,
        decode_delta_ns=(_seconds(trial["engine_delta"], decode)
                         - _seconds(control["engine_delta"], decode)) * 1_000_000_000,
        prefill_delta_ns=(_seconds(trial["engine_delta"], prefill)
                          - _seconds(control["engine_delta"], prefill)) * 1_000_000_000,
        queue_delta_ns=(_seconds(trial["engine_delta"], queue)
                        - _seconds(control["engine_delta"], queue)) * 1_000_000_000,
        e2e_delta_ns=(_seconds(trial["engine_delta"], elapsed)
                      - _seconds(control["engine_delta"], elapsed)) * 1_000_000_000,
        cause="unresolved",
        resume_after_decode=_resume_order(trial),
        missing_observation="decode-phase GPU clock/power/throttle, worker zero-progress and forward/batch schedule",
    )
    return result


def analyze_pairs(document):
    """Analyze both named pairs in fixed order, never a selected subset."""
    return [analyze_pair(document, "A10", "B08"),
            analyze_pair(document, "A14", "B12")]
