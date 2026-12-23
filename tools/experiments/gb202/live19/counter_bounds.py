"""Bounds on work completed between two times, using cumulative counters.

Pass already verified samples from one uninterrupted generation on a shared
clock. The counter must refer to the sample time. A smoothed rate is not a
counter. These bounds cover sampling gaps, not clock or attribution errors.
"""


def counter_bounds(samples, start, end):
    """Bound count(end) - count(start) without assuming a rate between samples."""
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("invalid interval")
    if type(samples) not in (list, tuple) or len(samples) < 2:
        raise ValueError("expected at least two samples")
    previous_stamp = previous_count = -1
    before_start = after_start = before_end = after_end = None
    for pair in samples:
        if type(pair) not in (list, tuple) or len(pair) != 2:
            raise ValueError("expected timestamp and cumulative count")
        stamp, count = pair
        if type(stamp) is not int or type(count) is not int or min(stamp, count) < 0:
            raise ValueError("expected nonnegative integer observations")
        if stamp <= previous_stamp or count < previous_count:
            raise ValueError("unordered samples or counter reset")
        if stamp <= start:
            before_start = count
        if stamp >= start and after_start is None:
            after_start = count
        if stamp <= end:
            before_end = count
        if stamp >= end and after_end is None:
            after_end = count
        previous_stamp, previous_count = stamp, count

    if before_start is None or after_end is None:
        raise ValueError("samples must bracket both endpoints")
    return max(0, before_end - after_start), after_end - before_start


def fleet_bounds(by_rank, start, end):
    """Sum per-card bounds over the same interval. Never extrapolate missing ranks."""
    if (type(by_rank) is not dict or len(by_rank) not in (1, 2, 4)
            or set(by_rank) != {str(i) for i in range(len(by_rank))}):
        raise ValueError("expected contiguous card identifiers")
    pairs = [counter_bounds(samples, start, end) for samples in by_rank.values()]
    return tuple(map(sum, zip(*pairs)))
