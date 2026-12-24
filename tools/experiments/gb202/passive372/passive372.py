# SPDX-License-Identifier: MIT
"""Bounded ordinal linkage for one fully observed decode request."""

REQUIRED_INTERNAL_SIGNAL = (
    "request_id", "iteration_index", "group_index", "engine_core_timestamp_ns",
    "post_truncation_group_tokens", "stop_reason", "full_coverage",
)


def _unknown(reason):
    return dict(status="unknown", reason=reason,
                required_internal_signal=REQUIRED_INTERNAL_SIGNAL,
                per_token_itl=None)


def link_ordinal(*, scrapes, groups, active_request_ids, generation, clock_id,
                 client_clock_id, phase, complete):
    if len(active_request_ids) != 1:
        return _unknown("multi-request-unattributed")
    if phase != "decode":
        return _unknown("phase-boundary")
    if not complete:
        return _unknown("incomplete-coverage")
    if clock_id != client_clock_id:
        return _unknown("clock-mismatch")
    if not generation or not groups:
        return _unknown("count-mismatch")

    events = []
    previous_end = None
    previous_count = 0
    ordinal = 0
    for scrape in scrapes:
        start = scrape["start_ns"]
        end = scrape["end_ns"]
        count = scrape["cumulative_count"]
        if scrape["generation"] != generation or scrape["clock_id"] != clock_id:
            return _unknown("generation-mismatch")
        if (type(start) is not int or type(end) is not int or start >= end
                or type(count) is not int or count < previous_count
                or (previous_end is not None and start < previous_end)):
            return _unknown("counter-order")
        if previous_end is not None and start > previous_end:
            return _unknown("coverage-gap")
        for _ in range(count - previous_count):
            if ordinal >= len(groups):
                return _unknown("count-mismatch")
            group = groups[ordinal]
            client_time = group["client_time_ns"]
            if group["clock_id"] != clock_id:
                return _unknown("clock-mismatch")
            if type(client_time) is not int or type(group["tokens"]) is not int:
                return _unknown("inconsistent-time")
            lag_upper = client_time - start
            if lag_upper < 0:
                return _unknown("inconsistent-time")
            events.append(dict(ordinal=ordinal, engine_interval_ns=(start, end),
                               client_time_ns=client_time,
                               group_tokens=group["tokens"],
                               lag_lower_ns=max(0, client_time - end),
                               lag_upper_ns=lag_upper,
                               engine_timestamp_exact_ns=None))
            ordinal += 1
        previous_end = end
        previous_count = count
    if ordinal != len(groups):
        return _unknown("count-mismatch")
    return dict(status="linked", reason=None, events=events, per_token_itl=None)
