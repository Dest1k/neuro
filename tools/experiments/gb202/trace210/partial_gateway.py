"""Bounds from partial, synchronous gateway and freeze observations.

Only the gateway registry can certify absence of registered requests. Each
window must cover a single counter epoch. Unregistered paths, engine state,
GPU availability and delivered-token quality cannot be inferred here.
"""
from bisect import bisect_right


def _rows(rows, width):
    for row in rows:
        if (type(row) not in (list, tuple) or len(row) != width
                or any(type(v) is not int for v in row)):
            raise ValueError("expected an integer observation tuple")
        yield tuple(row)


def idle_ranges(gateway_samples):
    """Private time ranges from (time_ns, active, admitted, completed).

    Counters may be rebased, including when a request predates observation.
    An idle endpoint alone is insufficient. New work may both start and
    finish between two polls, changing both cumulative counters.
    """
    ranges = []
    previous = None
    for row in _rows(gateway_samples, 4):
        t, active, admitted, completed = row
        if min(active, admitted, completed) < 0:
            raise ValueError("negative gateway count")
        if previous is not None:
            start, prior, a, c = previous
            if (start >= t or admitted < a or completed < c
                    or active - prior != (admitted - a) - (completed - c)):
                raise ValueError("discontinuous gateway sample or counter epoch")
            if active == prior == 0 and admitted == a and completed == c:
                if ranges and ranges[-1][1] == start:
                    ranges[-1] = ranges[-1][0], t
                else:
                    ranges.append((start, t))
        previous = row
    return ranges


def _observe(totals, ranges, observations):
    # All comparisons are on time bounds. An observation can straddle two
    # disjoint idle ranges. Count the observation once and clip both pieces.
    ends = [end for _, end in ranges]
    previous = None
    for left, right, x, y in _rows(observations, 4):
        if left >= right or (previous is not None and left < previous):
            raise ValueError("invalid or overlapping observation brackets")
        if x not in (0, 1) or y not in (0, 1):
            raise ValueError("invalid freeze flags")
        previous = right
        bucket = totals["mixed" if x != y else "frozen" if x else "clear"]
        bucket["observations"] += 1
        overlap = 0
        i = bisect_right(ends, left)
        while i < len(ranges) and ranges[i][0] < right:
            a, b = ranges[i]
            overlap += min(right, b) - max(left, a)
            i += 1
        if overlap:
            bucket["intersecting"] += 1
            bucket["overlap_ns"] += overlap
            if overlap == right - left:
                bucket["contained"] += 1
                bucket["contained_width_ns"] += overlap


def partial_gateway(windows, *, guard_edges=False):
    """Return duration aggregates only, with no times or request identifiers.

    The first and last samples delimit each window independently. Only
    within-window counter differences enter admitted_delta and completed_delta.
    peak_active is the maximum sampled depth, or None without samples.
    With k active at the previous poll and d completions, at least
    max(0, k - d) requests survived the whole interval. Count its duration
    once when that bound is positive. All other time outside idle_ranges
    is ambiguous, including full turnover at unchanged positive depth.

    Each window provides gateway_samples and nonoverlapping freeze_observations
    of (left_ns, right_ns, flag_a, flag_b) in the same time coordinates.
    Frozen and clear require both flags equal to 1 and 0 respectively. Mixed
    readings remain separate. Widths measure *bracket geometry*, never dwell
    time. Even consecutive matching samples cannot prove continuous freezing.

    With guard_edges=True shrink each certified range at both ends by the
    window's clock_shift_margin_ns for a sensitivity check on relative clock
    offsets. This does not change idle_ns. A common absolute time shift of
    both streams cancels, requiring no such guard. Neither view imputes
    coverage between windows or matches individual requests to transitions.
    """
    if type(guard_edges) is not bool:
        raise ValueError("guard_edges must be boolean")
    observations = {key: dict(observations=0, intersecting=0, overlap_ns=0,
                              contained=0, contained_width_ns=0)
                    for key in ("frozen", "clear", "mixed")}
    lengths = []
    spans = []
    count = samples = span_ns = comparison_ns = 0
    busy_ns = admitted_delta = completed_delta = 0
    peak_active = None
    for window in windows:
        rows = list(window["gateway_samples"])
        ranges = idle_ranges(rows)
        count += 1
        samples += len(rows)
        if rows:
            peak = max(row[1] for row in rows)
            peak_active = peak if peak_active is None else max(peak_active, peak)
        if len(rows) >= 2:
            start, end = rows[0][0], rows[-1][0]
            spans.append((start, end))
            span_ns += end - start
            admitted_delta += rows[-1][2] - rows[0][2]
            completed_delta += rows[-1][3] - rows[0][3]
            for prev, cur in zip(rows, rows[1:]):
                if prev[1] > cur[3] - prev[3]:
                    busy_ns += cur[0] - prev[0]
        lengths.extend(b - a for a, b in ranges)
        if guard_edges:
            margin = window["clock_shift_margin_ns"]
            if type(margin) is not int or margin < 0:
                raise ValueError("invalid clock margin")
            ranges = [(a + margin, b - margin) for a, b in ranges if b - a > 2 * margin]
        comparison_ns += sum(b - a for a, b in ranges)
        _observe(observations, ranges, window["freeze_observations"])

    spans.sort()
    if any(end > start for (_, end), (start, _) in zip(spans, spans[1:])):
        raise ValueError("gateway windows overlap")
    bracket_ns = sum(v["overlap_ns"] for v in observations.values())
    idle_ns = sum(lengths)
    idle_upper_ns = span_ns - busy_ns
    return dict(windows=count, gateway_samples=samples, gateway_span_ns=span_ns,
                admitted_delta=admitted_delta, completed_delta=completed_delta,
                peak_active=peak_active, busy_proven_ns=busy_ns,
                ambiguous_ns=idle_upper_ns - idle_ns, idle_upper_ns=idle_upper_ns,
                idle_ranges=len(lengths), idle_lengths_ns=sorted(lengths), idle_ns=idle_ns,
                guard_edges=guard_edges, comparison_ns=comparison_ns,
                no_bracket_ns=comparison_ns - bracket_ns, brackets=observations)
