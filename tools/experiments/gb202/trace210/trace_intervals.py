"""TRACE210. Offline interval accounting on one integer nanosecond axis.

The caller supplies complete coverage of the admission-to-delivery registry.
Missing or uncertain instrumentation must be left uncovered or excluded.
Do not pass request contents, identifiers or raw log records.
"""
from bisect import bisect_right
from datetime import datetime, timedelta

_SECOND = 1_000_000_000
_HOUR = 3600 * _SECOND
_DAY = 24 * _HOUR
DEFAULT_EDGES_NS = (100_000_000, 250_000_000, 500_000_000,
                    *(_SECOND * n for n in (1, 2, 5, 10, 30, 60, 300)))


def _interval(a, b):
    if type(a) is not int or type(b) is not int or a >= b:
        raise ValueError("expected increasing integer nanosecond endpoints")


def _clip(rows, start, end):
    result = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 2:
            raise ValueError("expected interval pairs")
        a, b = row
        _interval(a, b)
        if b > start and a < end:
            result.append((max(a, start), min(b, end)))
    return result


def _merge(rows):
    out = []
    for a, b in sorted(rows):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _minus(base, cuts):
    """Difference of two sorted disjoint interval unions."""
    out = []
    i = 0
    for a, b in base:
        while i < len(cuts) and cuts[i][0] < b:
            left, right = cuts[i]
            if left > a:
                out.append((a, left))
            a = max(a, right)
            if right >= b:
                break
            i += 1
        if a < b:
            out.append((a, b))
    return out


def _concurrency(usable, requests):
    """Sweep half-open requests. A hole cuts the output, not the live count."""
    changes = {edge: 0 for row in usable for edge in row}
    for a, b in requests:
        changes[a] = changes.get(a, 0) + 1
        changes[b] = changes.get(b, 0) - 1
    times = sorted(changes)
    i = active = 0
    out = []
    for a, b in zip(times, times[1:]):
        active += changes[a]
        while i < len(usable) and usable[i][1] <= a:
            i += 1
        if i == len(usable):
            break
        if a < usable[i][0]:
            continue
        if out and out[-1][1:] == (a, active):
            out[-1] = (out[-1][0], b, active)
        else:
            out.append((a, b, active))
    return out


def _work_until(t):
    """Working ns since an arbitrary Monday, even across many whole weeks."""
    days, time = divmod(t, _DAY)
    weeks, day = divmod(days, 7)
    whole = (weeks * 5 + min(day, 5)) * 9 * _HOUR
    return whole + (min(max(time - 9 * _HOUR, 0), 9 * _HOUR) if day < 5 else 0)


def _distribution(gaps, group, edges):
    # Attribute a complete observation once, to its start. Split only its time.
    lengths = []
    bins = [dict(lo_ns=a, hi_ns=b, count=0, time_ns=0)
            for a, b in zip((0, *edges), (*edges, None))]
    censored = dict(count=0, left_count=0, right_count=0, both_count=0, time_ns=0)
    for gap in gaps:
        d = gap["duration_ns"]
        time = d if group == "all" else gap[group + "_ns"]
        starts = group == "all" or group == gap["start_group"]
        left, right = gap["left_censored"], gap["right_censored"]
        if left or right:
            censored["time_ns"] += time
            if starts:
                censored["count"] += 1
                censored["left_count"] += left
                censored["right_count"] += right
                censored["both_count"] += left and right
        else:
            bucket = bins[bisect_right(edges, d)]
            bucket["time_ns"] += time
            if starts:
                bucket["count"] += 1
                lengths.append(d)
    lengths.sort()
    n = len(lengths)
    complete = dict(count=n, time_ns=sum(b["time_ns"] for b in bins), bins=bins,
                    min_ns=lengths[0] if n else None, max_ns=lengths[-1] if n else None)
    for p in (50, 90, 95, 99):
        complete[f"p{p}_ns"] = lengths[(p * n - 1) // 100] if n else None
    return complete, censored


def trace_intervals(start_ns, end_ns, *, origin_msk, coverage, exclusions,
                    requests, bin_edges_ns=DEFAULT_EDGES_NS):
    """Summarize [start_ns, end_ns) using offsets from origin_msk (+03:00).

    coverage and requests are iterables of (start, end) pairs, the latter
    covering admission through delivery. Endpoints outside the report are
    clipped. Every request counts, even when two intervals are identical.
    exclusions maps reason names to intervals. Per-reason durations include
    overlap with other reasons, only within coverage. Totals use their union.

    concurrency contains (start, end, depth) spans including zero. A gap
    touching either edge of a usable interval is censored at that edge.
    Only complete gaps enter histograms and nearest-rank percentiles. Bins
    are [lo_ns, hi_ns), with None for the unbounded last upper endpoint.

    work is Mon–Fri 09:00–18:00 in fixed MSK, without holiday adjustments.
    rest covers the complement. Gap counts and quantiles use the group of
    the observed start. Time contributions use the actual overlap, bucketed
    by the full gap length. Crossing a calendar boundary never restarts a gap.
    For time shares divide bin time_ns by complete.time_ns or idle_ns as
    appropriate, only when the chosen denominator is positive.
    """
    _interval(start_ns, end_ns)
    if not isinstance(origin_msk, datetime) or origin_msk.utcoffset() != timedelta(hours=3):
        raise ValueError("origin_msk must be an aware datetime at UTC+03:00")
    if not isinstance(exclusions, dict) or any(
            type(k) is not str or not k.strip() for k in exclusions):
        raise ValueError("expected named exclusion categories")
    edges = tuple(bin_edges_ns)
    for low, high in zip((0, *edges), edges):
        _interval(low, high)
    zero = ((origin_msk.weekday() * 24 + origin_msk.hour) * _HOUR
            + (origin_msk.minute * 60 + origin_msk.second) * _SECOND
            + origin_msk.microsecond * 1000)

    def work(a, b):
        return _work_until(zero + b) - _work_until(zero + a)

    covered = _merge(_clip(coverage, start_ns, end_ns))
    by_reason = {k: _merge(_clip(v, start_ns, end_ns)) for k, v in exclusions.items()}
    cuts = _merge(r for rows in by_reason.values() for r in rows)
    usable = _minus(covered, cuts)
    missing = _minus([(start_ns, end_ns)], covered)
    excluded = _minus(covered, usable)
    rows = _clip(requests, start_ns, end_ns)
    concurrency = _concurrency(usable, rows)
    busy = _merge((a, b) for a, b, depth in concurrency if depth)
    ends = [b for a, b in usable]
    request_count = 0
    for a, b in rows:
        i = bisect_right(ends, a)
        if i < len(usable) and usable[i][0] < b:
            request_count += 1

    boundaries = {t for pair in usable for t in pair}
    gaps = []
    for a, b, depth in concurrency:
        if depth:
            continue
        duration = work(a, b)
        gaps.append(dict(start_ns=a, end_ns=b, duration_ns=b - a,
                         left_censored=a in boundaries, right_censored=b in boundaries,
                         start_group="work" if work(a, a + 1) else "rest",
                         work_ns=duration, rest_ns=b - a - duration))

    def summarize(group, length):
        def total(spans):
            return sum(length(a, b) for a, b in spans)

        by_depth = {}
        for a, b, depth in concurrency:
            t = length(a, b)
            if t:
                by_depth[depth] = by_depth.get(depth, 0) + t
        complete, censored = _distribution(gaps, group, edges)
        covered_ns = total(covered)
        return dict(period_ns=length(start_ns, end_ns), coverage_ns=covered_ns,
                    missing_ns=total(missing), excluded_ns=total(excluded),
                    excluded_by_category_ns={k: covered_ns - total(_minus(covered, v))
                                             for k, v in by_reason.items()},
                    usable_ns=total(usable), busy_ns=total(busy), idle_ns=by_depth.get(0, 0),
                    concurrency_ns=by_depth, peak=max(by_depth, default=None),
                    concurrent_ns=sum(t for n, t in by_depth.items() if n > 1),
                    request_ns=sum(n * t for n, t in by_depth.items()),
                    complete=complete, censored=censored)

    return dict(coverage=covered, missing=missing, excluded=excluded, usable=usable,
                request_count=request_count, busy=busy, concurrency=concurrency, gaps=gaps,
                all=summarize("all", lambda a, b: b - a),
                work=summarize("work", work),
                rest=summarize("rest", lambda a, b: b - a - work(a, b)))
