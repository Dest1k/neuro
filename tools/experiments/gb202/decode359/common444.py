# SPDX-License-Identifier: MIT
"""Aggregate guaranteed TP4 kernel overlap over disjoint decode windows."""
from functools import partial

if __package__:
    from . import bound370, flow428, kernels359
else:
    import flow428
    import bound370
    import kernels359

_RANKS = ("0", "1", "2", "3")


def _check(condition):
    if not condition:
        raise ValueError("inconsistent common evidence")


def _windows(intervals):
    if type(intervals) not in (list, tuple) or not intervals:
        raise ValueError("expected nonempty windows")
    windows = []
    previous_end = None
    for pair in intervals:
        start, end = kernels359._interval(pair)
        if previous_end is not None and start < previous_end:
            raise ValueError("overlapping or unordered windows")
        windows.append((start, end))
        previous_end = end
    return windows


def _aggregate(values):
    if any(value is None for value in values):
        return None
    lower = sum(value["total_ns"] for value in values)
    positive = sum(1 for value in values if value["total_ns"] > 0)
    max_len = max((value["max_len_ns"] for value in values), default=0)
    return {
        "lower_ns": lower,
        "positive_windows": positive,
        "max_len_ns": max_len,
    }


def combine(cards, *, intervals, clock_id, decode_error_ns):
    """Aggregate duration bounds independently across ordered decode windows.

    Supply device traces already correlated to the four ranks and one clock.
    decode_ns is the sum of nominal window lengths. With uncertain endpoints
    lower_ns / decode_ns need not be a lower bound on the actual fraction.
    A zero lower bound means no overlap was proved. Missing evidence is None.
    """
    return _combine(kernels359.summarize, cards, intervals, clock_id, decode_error_ns)


def combine_bound(cards, *, expected, intervals, clock_id, decode_error_ns):
    """Match original records to an independent device and context map.

    A mismatched rank invalidates its metrics and the four-way total.
    """
    summarize = partial(bound370.summarize_bound, expected=expected)
    return _combine(summarize, cards, intervals, clock_id, decode_error_ns)


def _combine(summarize, cards, intervals, clock_id, decode_error_ns):
    windows = _windows(intervals)
    decode_ns = sum(end - start for start, end in windows)
    by_rank_values = {rank: [] for rank in _RANKS}
    all_four_values = []

    for window in windows:
        summary = summarize(
            cards,
            decode_ns=window,
            decode_error_ns=decode_error_ns,
            clock_id=clock_id,
        )
        fragmented = flow428.fragmentation(
            summary, decode_ns=window)
        four = fragmented["all_four"]
        for rank in _RANKS:
            row = fragmented["by_rank"][rank]
            by_rank_values[rank].append(row)
            if row is not None and four is not None:
                _check(four["total_ns"] <= row["total_ns"])
        all_four_values.append(four)

    by_rank = {
        rank: _aggregate(by_rank_values[rank])
        for rank in _RANKS
    }
    all_four = _aggregate(all_four_values)
    _check(not (
        any(value is None for value in by_rank.values())
        and all_four is not None))

    return {
        "by_rank": by_rank,
        "all_four": all_four,
        "decode_ns": decode_ns,
    }
