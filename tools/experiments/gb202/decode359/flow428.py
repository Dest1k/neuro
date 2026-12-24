# SPDX-License-Identifier: MIT
"""Fragmentation of guaranteed overlap intervals from kernels359.summarize."""

_NS_LIMIT = 1 << 63


def _ns(value):
    return type(value) is int and 0 <= value < _NS_LIMIT


def _window(decode_ns):
    if type(decode_ns) not in (tuple, list) or len(decode_ns) != 2:
        raise ValueError("invalid decode_ns")
    start, end = decode_ns
    if not (_ns(start) and _ns(end) and start < end):
        raise ValueError("invalid decode_ns")
    return start, end


def _metrics(group, window):
    if group is None:
        return None
    if type(group) is not dict:
        raise ValueError("invalid summary group")
    if "intervals_ns" not in group or "lower_ns" not in group:
        raise ValueError("invalid summary group")
    intervals = group["intervals_ns"]
    lower = group["lower_ns"]
    if type(intervals) not in (tuple, list):
        raise ValueError("invalid intervals")
    if not _ns(lower):
        raise ValueError("invalid lower_ns")

    lo, hi = window
    segments = longest = largest_gap = total = 0
    edge = lo
    for pair in intervals:
        if type(pair) not in (tuple, list) or len(pair) != 2:
            raise ValueError("invalid interval")
        start, end = pair
        if not (_ns(start) and _ns(end) and edge <= start < end <= hi):
            raise ValueError("outside window, overlapping or unordered")
        if not segments or start != edge:
            segments += 1
            run_start = start
        largest_gap = max(largest_gap, start - edge)
        longest = max(longest, end - run_start)
        total += end - start
        edge = end
    if total != lower:
        raise ValueError("invalid lower_ns")
    return {
        "segments": segments,
        "max_len_ns": longest,
        "max_gap_ns": max(largest_gap, hi - edge),
        "total_ns": total,
    }


def fragmentation(summary, *, decode_ns):
    """Return segment, longest, largest-gap, and total metrics per group.

    by_rank entries and all_four preserve None. An explicit empty interval
    list yields zero segments and a gap covering the whole decode window.
    """
    window = _window(decode_ns)
    if type(summary) is not dict:
        raise ValueError("invalid summary")
    by_rank = summary.get("by_rank")
    if type(by_rank) is not dict or "all_four" not in summary:
        raise ValueError("invalid summary")

    ranks = ("0", "1", "2", "3")
    if set(by_rank) != set(ranks):
        raise ValueError("expected TP4 ranks")
    if any(group is None for group in by_rank.values()) and summary["all_four"] is not None:
        raise ValueError("incomplete TP4 overlap")
    return {
        "by_rank": {
            rank: _metrics(group, window)
            for rank, group in by_rank.items()
        },
        "all_four": _metrics(summary["all_four"], window),
    }
