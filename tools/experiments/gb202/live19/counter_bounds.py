"""Bounds on work completed between two times, using cumulative counters.

Pass already verified samples from one uninterrupted generation on a shared
clock. A smoothed rate cannot serve as a counter. These bounds assume
correct attribution and clock alignment.
"""


def counter_bounds(samples, start, end, *, read_before_stamp=False):
    """Bound count(end) - count(start) without interpolating.

    Default samples refer exactly to their timestamps. For serialized
    NPROG1 reads, the load precedes the stamp and follows the previous
    stamp. At a boundary we need a load definitely beyond that tick to
    bound the count from above. The first stamp alone cannot prove this.
    """
    if type(read_before_stamp) is not bool:
        raise ValueError("invalid sampling mode")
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
        past_start = previous_stamp > start if read_before_stamp else stamp >= start
        past_end = previous_stamp > end if read_before_stamp else stamp >= end
        if past_start and after_start is None:
            after_start = count
        if stamp <= end:
            before_end = count
        if past_end and after_end is None:
            after_end = count
        previous_stamp, previous_count = stamp, count

    if before_start is None or after_end is None:
        raise ValueError("samples must bracket both endpoints")
    return max(0, before_end - after_start), after_end - before_start


def fleet_bounds(by_rank, start, end, *, read_before_stamp=False):
    """Sum per-card bounds over the same interval. Never extrapolate missing ranks."""
    if (type(by_rank) is not dict or len(by_rank) not in (1, 2, 4)
            or set(by_rank) != {str(i) for i in range(len(by_rank))}):
        raise ValueError("expected contiguous card identifiers")
    pairs = [counter_bounds(samples, start, end, read_before_stamp=read_before_stamp)
             for samples in by_rank.values()]
    return tuple(map(sum, zip(*pairs)))


def common_window(by_rank, warmup_ns, length_ns):
    """Return the earliest shared four-card interval after continuous warmup.

    Inputs are verified, half-open runs of uninterrupted work on a shared
    clock. Even touching runs have separate warmups. Select counter samples
    from the corresponding run on each card before calling fleet_bounds.
    """
    if (type(warmup_ns) is not int or warmup_ns < 0
            or type(length_ns) is not int or length_ns <= 0):
        raise ValueError("invalid warmup or length")
    if type(by_rank) is not dict or set(by_rank) != {"0", "1", "2", "3"}:
        raise ValueError("expected four cards")
    for runs in by_rank.values():
        if type(runs) is not list:
            raise ValueError("expected a list of intervals")
        previous_end = 0
        for pair in runs:
            if type(pair) not in (tuple, list) or len(pair) != 2:
                raise ValueError("expected two endpoints")
            start, end = pair
            if type(start) is not int or type(end) is not int or not previous_end <= start < end:
                raise ValueError("invalid or overlapping runs")
            previous_end = end

    streams = [iter(runs) for runs in by_rank.values()]
    current = [next(stream, None) for stream in streams]
    while None not in current:
        start = max(left for left, _ in current) + warmup_ns
        boundary = min(right for _, right in current)
        if start + length_ns <= boundary:
            return start, start + length_ns
        # A later intersection cannot use a run ending at this boundary.
        for i, (_, end) in enumerate(current):
            if end == boundary:
                current[i] = next(streams[i], None)
    return None
