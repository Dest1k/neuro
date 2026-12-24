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


def _adjacent(left, right):
    return (left is not None and left.generation == right.generation
            and left.engine_index == right.engine_index
            and left.sequence + 1 == right.sequence)


def shadow_report(results):
    """Compare category changes in each complete batch with its latest-only view.

    An endpoint change can represent one identical ordered pair in that
    batch, including the edge from the preceding contiguous read. No edge
    is inferred across a gap, source change or error.
    """
    total = collapsed = max_batch = max_span = max_run = 0
    transitions = latest = matched = 0
    previous = None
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
            previous = None
            continue
        if not observations:
            if result.snapshot is None:
                no_data_reads += 1
                previous = None
            else:
                cached_reads += 1
            continue
        if not result.valid or result.snapshot != observations[-1]:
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
        if not _adjacent(previous, observations[0]):
            previous = None
        start = category(previous) if previous is not None else None
        end = category(observations[-1])
        endpoint_change = start is not None and start != end
        latest += int(endpoint_change)
        represented = False
        last_category = start
        run_kind = run_length = 0
        for index, snapshot in enumerate(observations):
            if index and not _adjacent(previous, snapshot):
                raise ValueError("discontinuous observations inside one read")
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
            if last_category is not None and last_category != phase:
                transitions += 1
                if endpoint_change and last_category == start and phase == end:
                    represented = True
            last_category = phase
            if kind == run_kind:
                run_length += 1
            else:
                run_kind, run_length = kind, 1
            max_run = max(max_run, run_length)
            if index < count - 1:
                collapsed_kinds[kind] = collapsed_kinds.get(kind, 0) + 1
                collapsed_categories[phase] = collapsed_categories.get(phase, 0) + 1
            previous = snapshot
        matched += int(represented)
        delivered_kinds.add(observations[-1].kind)
        delivered_categories.add(end)

    return {
        "total_statuses": total,
        "collapsed_statuses": collapsed,
        "collapsed_fraction": collapsed / total if total else 0,
        "max_collapsed_in_read": max_batch,
        "max_collapsed_span_ns": max_span,
        "max_collapsed_run_of_kind": max_run,
        "category_transitions": transitions,
        "latest_transitions": latest,
        "hidden_transitions": transitions - matched,
        "shortcut_transitions": latest - matched,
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
