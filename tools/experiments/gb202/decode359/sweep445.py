# SPDX-License-Identifier: MIT
"""Aggregate decode-window overlap from one sweeping kernel summary."""
from functools import partial

if __package__:
    from . import bound370, common444, kernels359
else:
    import bound370
    import common444
    import kernels359


def _window_stats(group, windows, decode_error_ns):
    if group is None:
        return None
    intervals = group["intervals_ns"]
    count = len(intervals)
    position = 0
    stats = []

    for start, end in windows:
        lo = start + decode_error_ns
        hi = end - decode_error_ns
        total = 0
        longest = 0

        if lo < hi:
            while position < count and intervals[position][1] <= lo:
                position += 1
            index = position
            run_start = run_end = None
            while index < count and intervals[index][0] < hi:
                a, b = intervals[index]
                a = max(a, lo)
                b = min(b, hi)
                if a < b:
                    total += b - a
                    if run_start is None:
                        run_start, run_end = a, b
                    elif a <= run_end:
                        run_end = max(run_end, b)
                    else:
                        longest = max(longest, run_end - run_start)
                        run_start, run_end = a, b
                index += 1
            if run_start is not None:
                longest = max(longest, run_end - run_start)

        stats.append({"total_ns": total, "max_len_ns": longest})
    return stats


def combine(cards, *, intervals, clock_id, decode_error_ns):
    """Return the common444 result with one spanning kernels359 summary."""
    return _combine(kernels359.summarize, cards, intervals, clock_id, decode_error_ns)


def combine_bound(cards, *, expected, intervals, clock_id, decode_error_ns):
    """Check the independent rank map once before reducing the capture."""
    summarize = partial(bound370.summarize_bound, expected=expected)
    return _combine(summarize, cards, intervals, clock_id, decode_error_ns)


def _combine(summarize, cards, intervals, clock_id, decode_error_ns):
    # Each rank has one continuous coverage span. Checking the outer
    # extremes is equivalent to checking every window for full coverage.
    windows = common444._windows(intervals)
    decode_ns = sum(end - start for start, end in windows)
    summary = summarize(
        cards,
        decode_ns=(windows[0][0], windows[-1][1]),
        decode_error_ns=decode_error_ns,
        clock_id=clock_id,
    )

    rank_stats = {
        rank: _window_stats(
            summary["by_rank"][rank], windows, decode_error_ns)
        for rank in common444._RANKS
    }
    four_stats = _window_stats(
        summary["all_four"], windows, decode_error_ns)

    for rank in common444._RANKS:
        rows = rank_stats[rank]
        if rows is not None and four_stats is not None:
            for row, four in zip(rows, four_stats):
                common444._check(four["total_ns"] <= row["total_ns"])

    by_rank = {
        rank: None if rows is None else common444._aggregate(rows)
        for rank, rows in rank_stats.items()
    }
    all_four = (
        None if four_stats is None
        else common444._aggregate(four_stats)
    )
    common444._check(not (
        any(value is None for value in by_rank.values())
        and all_four is not None))

    return {
        "by_rank": by_rank,
        "all_four": all_four,
        "decode_ns": decode_ns,
    }
