# SPDX-License-Identifier: MIT
"""Compare grouped counter arrivals on two client-relative clocks."""


def _total(stream):
    if type(stream) is not list or not stream:
        raise ValueError("expected a nonempty list of progress observations")
    previous_ns = total = 0
    for row in stream:
        if type(row) not in (tuple, list) or len(row) != 2:
            raise ValueError("expected an elapsed time and a cumulative count")
        elapsed, count = row
        if type(elapsed) is not int or elapsed < previous_ns:
            raise ValueError("elapsed nanoseconds must be nonnegative and nondecreasing")
        if type(count) is not int or count <= total:
            raise ValueError("cumulative counts must be positive and strictly increasing")
        previous_ns, total = elapsed, count
    return total


def _ranges(a, b):
    """Yield (previous, end, delay) for thresholds in (previous, end]."""
    total = _total(a)
    if _total(b) != total:
        raise ValueError("different final counts")

    i = j = covered = 0
    while covered < total:
        time_a, count_a = a[i]
        time_b, count_b = b[j]
        end = min(count_a, count_b)
        # Both current rows first reach every threshold in (covered, end].
        yield covered, end, time_b - time_a
        if count_a == end:
            i += 1
        if count_b == end:
            j += 1
        covered = end


def compare(a, b):
    """Measure how late or early b first reaches each observed count relative to a.

    Each row is (elapsed_ns, cumulative_tokens). A common range of counts has
    one arrival time per stream, regardless of how many counts it covers.
    """
    max_lag = max_lead = late_count = area = 0
    for covered, end, delay in _ranges(a, b):
        if delay > 0:
            max_lag = max(max_lag, delay)
            late_count += end - covered
            area += delay * (end - covered)
        else:
            max_lead = max(max_lead, -delay)
    return dict(total=a[-1][1], max_lag_ns=max_lag, max_lead_ns=max_lead,
                late_count=late_count, lag_area_ns=area)


def run_lag(a, b, tolerance_ns):
    """Earliest longest run of cumulative thresholds exceeding a delay tolerance.

    Return its inclusive first and last thresholds and summed excess (ns
    times thresholds). The neutral result is (0, 0, 0). Use complete counter
    streams only. This describes grouped deliveries, never individual ITL.
    """
    if type(tolerance_ns) is not int or tolerance_ns < 0:
        raise ValueError("expected a nonnegative integer tolerance")
    start = area = longest = 0
    best = (0, 0, 0)
    for covered, end, delay in _ranges(a, b):
        if delay <= tolerance_ns:
            start = area = 0
            continue
        if not start:
            start = covered + 1
        area += (end - covered) * (delay - tolerance_ns)
        length = end - start + 1
        if length > longest:
            longest = length
            best = (start, end, area)
    return best


def milestones(summary):
    """Client counter points from a closed usage.summarize result, or None.

    Do not use the timestamps of visible text as counter timestamps. A partial
    sequence cannot be repaired using the final usage row.
    """
    mode = summary["counter_mode"]
    if mode in ("partial", "final_only"):
        return None
    if mode != "continuous" or summary["missing_usage"] != 0:
        raise ValueError("inconsistent usage mode")
    counts = summary["token_increments"]
    times = [summary["first_increment_ns"], *summary["increment_gaps_ns"]]
    if (len(times) != len(counts) or not counts
            or any(type(n) is not int or n < 0 for n in times)
            or any(type(n) is not int or n <= 0 for n in counts)
            or type(summary["done_ns"]) is not int or type(summary["total_generated"]) is not int):
        raise ValueError("invalid counter series")
    points = []
    stamp = total = 0
    for ns, n in zip(times, counts):
        stamp += ns
        total += n
        points.append((stamp, total))
    if stamp > summary["done_ns"] or total != summary["total_generated"]:
        raise ValueError("counter series does not close")
    return points


def pair(a, b):
    """One matched request. Preserve text stalls even without continuous usage.

    The caller matches role, settings, body, cache, overlap and clock origin.
    Gaps are within the stream. Start and termination are separate.
    """
    if any(a[k] != b[k] for k in ("prompt_tokens", "total_generated")):
        raise ValueError("different request sizes")
    left, right = milestones(a), milestones(b)
    result = {"counter": None}
    if left is not None and right is not None:
        result["counter"] = compare(left, right)
    for key, summary in (("a", a), ("b", b)):
        gaps = sorted(summary["visible_gaps_ns"])
        first, last, done = (summary[k] for k in ("first_content_ns", "last_content_ns", "done_ns"))
        if (len(gaps) + 1 != summary["visible_events"]
                or any(type(x) is not int or x < 0 for x in (first, last, done, *gaps))
                or first + sum(gaps) != last or last > done):
            raise ValueError("invalid text series")
        result[key] = dict(first_ns=first, done_ns=done, tail_ns=done-last,
                           gap_p95_ns=gaps[(95*len(gaps)-1)//100] if gaps else None,
                           gap_max_ns=max(gaps, default=None))
    return result
