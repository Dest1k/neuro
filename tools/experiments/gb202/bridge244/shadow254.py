# SPDX-License-Identifier: MIT
"""Measure statuses hidden by latest-only consumption without inventing phases."""


def category(snapshot):
    if snapshot.kind.startswith("empty:"):
        return snapshot.kind
    if snapshot.stats.get("is_dummy", 0):
        return "dummy"
    has_context = (snapshot.stats.get("ctx_requests", 0) > 0
                   or snapshot.stats.get("ctx_tokens", 0) > 0)
    has_generation = (snapshot.stats.get("generation_requests", 0) > 0
                      or snapshot.stats.get("generation_tokens", 0) > 0)
    if has_context and has_generation:
        return "mixed"
    if has_context:
        return "prefill"
    if has_generation:
        return "decode"
    return "unknown"


def _timing(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "count": len(values),
        "p50_ns": ordered[(len(ordered) * 50 - 1) // 100],
        "p95_ns": ordered[(len(ordered) * 95 - 1) // 100],
        "max_ns": ordered[-1],
        "mean_ns": sum(values) // len(values),
    }


def shadow_report(results):
    total = collapsed = max_batch = max_span = max_run = transitions = 0
    cached_reads = no_data_reads = 0
    seen = set()
    all_kinds, delivered_kinds = set(), set()
    all_categories, delivered_categories = set(), set()
    collapsed_kinds, collapsed_categories = {}, {}
    timing, missing_timing = [], set()
    errors = {}

    for result in results:
        observations = result.observations
        if result.error is not None and result.error != "no_data":
            errors[result.error] = errors.get(result.error, 0) + 1
            continue
        if not observations:
            if result.snapshot is None:
                no_data_reads += 1
            else:
                cached_reads += 1
            continue
        if not result.valid:
            raise ValueError("valid observations require a valid result")
        count = len(observations)
        total += count
        collapsed += count - 1
        max_batch = max(max_batch, count - 1)
        if count > 1:
            span = observations[-1].source_time_ns - observations[0].source_time_ns
            if span < 0:
                raise ValueError("nonmonotonic source timestamps")
            max_span = max(max_span, span)
        previous = None
        run_kind = run_length = 0
        for index, snapshot in enumerate(observations):
            identity = (snapshot.generation, snapshot.engine_index, snapshot.sequence)
            if identity in seen:
                raise ValueError("duplicate observation")
            seen.add(identity)
            kind = snapshot.kind
            phase = category(snapshot)
            all_kinds.add(kind)
            all_categories.add(phase)
            if "frontend_lag_ns" in snapshot.stats:
                timing.append(snapshot.stats["frontend_lag_ns"])
            else:
                missing_timing.add(kind)
            if previous is not None and category(previous) != phase:
                transitions += 1
            if kind == run_kind:
                run_length += 1
            else:
                run_kind, run_length = kind, 1
            max_run = max(max_run, run_length)
            if index < count - 1:
                collapsed_kinds[kind] = collapsed_kinds.get(kind, 0) + 1
                collapsed_categories[phase] = collapsed_categories.get(phase, 0) + 1
            previous = snapshot
        delivered_kinds.add(observations[-1].kind)
        delivered_categories.add(category(observations[-1]))

    return {
        "total_statuses": total,
        "collapsed_statuses": collapsed,
        "collapsed_fraction": collapsed / total if total else 0,
        "max_collapsed_in_read": max_batch,
        "max_collapsed_span_ns": max_span,
        "max_collapsed_run_of_kind": max_run,
        "hidden_transitions": transitions,
        "never_delivered_kinds": sorted(all_kinds - delivered_kinds),
        "never_delivered_categories": sorted(all_categories - delivered_categories),
        "collapsed_by_kind": dict(sorted(collapsed_kinds.items())),
        "collapsed_by_category": dict(sorted(collapsed_categories.items())),
        "frontend_lag": _timing(timing),
        "missing_timing_kinds": sorted(missing_timing),
        "cached_reads": cached_reads,
        "no_data_reads": no_data_reads,
        "errors": dict(sorted(errors.items())),
    }
