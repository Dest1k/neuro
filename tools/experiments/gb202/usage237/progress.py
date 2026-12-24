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


def compare(a, b):
    """Measure how late or early b first reaches each observed count relative to a.

    Each row is (elapsed_ns, cumulative_tokens). A common range of counts has
    one arrival time per stream, regardless of how many counts it covers.
    """
    total = _total(a)
    if _total(b) != total:
        raise ValueError("different final counts")

    i = j = covered = 0
    max_lag = max_lead = late_count = area = 0
    while covered < total:
        time_a, count_a = a[i]
        time_b, count_b = b[j]
        end = min(count_a, count_b)
        # Both current rows first reach every threshold in (covered, end].
        delay = time_b - time_a
        if delay > 0:
            max_lag = max(max_lag, delay)
            late_count += end - covered
            area += delay * (end - covered)
        else:
            max_lead = max(max_lead, -delay)
        if count_a == end:
            i += 1
        if count_b == end:
            j += 1
        covered = end
    return dict(total=total, max_lag_ns=max_lag, max_lead_ns=max_lead,
                late_count=late_count, lag_area_ns=area)
