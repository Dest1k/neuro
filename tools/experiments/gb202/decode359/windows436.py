# SPDX-License-Identifier: MIT
"""Combine overlap359.summarize results for disjoint decode intervals."""
from fractions import Fraction

_LIMIT = 1 << 63


def _check(condition):
    if not condition:
        raise ValueError("inconsistent windows evidence")


def _interval(pair):
    _check(type(pair) in (tuple, list) and len(pair) == 2)
    start, end = pair
    _check(type(start) is int and type(end) is int and
           0 <= start < end < _LIMIT)
    return start, end


def combine(cards, *, intervals, elapsed_ns, clock_id, tiles_per_attempt,
            summarize):
    begin, finish = _interval(elapsed_ns)
    _check(type(intervals) in (tuple, list) and intervals)

    windows = []
    previous_end = None
    for pair in intervals:
        start, end = _interval(pair)
        _check(begin <= start < end <= finish)
        _check(previous_end is None or start >= previous_end)
        windows.append((start, end))
        previous_end = end

    durations = [end - start for start, end in windows]
    total_decode_ns = sum(durations)

    rank_order = None
    rank_values = None
    calendar = None
    calendar_speed = None
    top_values = []

    for index, (start, end) in enumerate(windows):
        summary = summarize(
            cards,
            decode_ns=(start, end),
            elapsed_ns=(begin, finish),
            clock_id=clock_id,
            tiles_per_attempt=tiles_per_attempt,
        )
        _check(type(summary) is dict)
        by_rank = summary.get("by_rank")
        _check(type(by_rank) is dict and by_rank and set(by_rank) == set(cards))
        _check(summary["decode_ns"] == end - start and
               summary["elapsed_ns"] == finish - begin)
        speed = summary.get("elapsed_th_s")
        _check(isinstance(speed, Fraction))
        top_lower = summary.get("decode_tiles_lower")
        _check(top_lower is None or
               (type(top_lower) is int and top_lower >= 0))
        top_speed = summary.get("decode_th_s_lower")
        _check(top_speed is None or isinstance(top_speed, Fraction))
        top_values.append((top_lower, top_speed))

        if rank_order is None:
            rank_order = list(by_rank)
            rank_values = {rank: [] for rank in rank_order}
            calendar = {}
            calendar_speed = speed
        else:
            _check(set(by_rank) == set(rank_order))
            _check(speed == calendar_speed)

        for rank in rank_order:
            entry = by_rank[rank]
            _check(type(entry) is dict)
            classified = entry.get("classified_tiles")
            _check(type(classified) is int and classified >= 0)
            rank_speed = entry.get("elapsed_th_s")
            _check(isinstance(rank_speed, Fraction))
            lower = entry.get("decode_tiles_lower")
            _check(lower is None or (type(lower) is int and lower >= 0))
            lower_speed = entry.get("decode_th_s_lower")
            _check((lower_speed is None) == (lower is None))
            _check(lower_speed is None or
                   (isinstance(lower_speed, Fraction) and lower_speed >= 0))

            calendar_value = (classified, rank_speed)
            if index == 0:
                calendar[rank] = calendar_value
            else:
                _check(calendar[rank] == calendar_value)
            rank_values[rank].append((lower, lower_speed))

    total_classified = sum(value[0] for value in calendar.values())
    total_known_lower = sum(
        lower
        for values in rank_values.values()
        for lower, _ in values
        if lower is not None
    )
    _check(total_known_lower <= total_classified)
    _check(sum(rate for _, rate in calendar.values()) == calendar_speed)
    top_known_lower = sum(
        lower for lower, _ in top_values if lower is not None
    )
    _check(top_known_lower <= total_classified)

    combined = {}
    for rank in rank_order:
        classified, rank_speed = calendar[rank]
        values = rank_values[rank]
        known_bounds = sum(
            lower for lower, _ in values if lower is not None
        )
        _check(known_bounds <= classified)
        if all(lower is not None and lower_speed is not None
               for lower, lower_speed in values):
            lower = sum(lower for lower, _ in values)
            lower_speed = sum(
                (speed * duration
                 for (_, speed), duration in zip(values, durations)),
                Fraction(0, 1),
            ) / total_decode_ns
        else:
            lower = None
            lower_speed = None
        combined[rank] = {
            "classified_tiles": classified,
            "decode_tiles_lower": lower,
            "elapsed_th_s": rank_speed,
            "decode_th_s_lower": lower_speed,
        }

    if (any(value["decode_tiles_lower"] is None
            for value in combined.values()) or
            any(lower is None or speed is None
                for lower, speed in top_values)):
        overall_lower = None
        overall_speed = None
    else:
        overall_lower = sum(lower for lower, _ in top_values)
        overall_speed = sum(
            (speed * duration
             for (_, speed), duration in zip(top_values, durations)),
            Fraction(0, 1),
        ) / total_decode_ns

    work_on_each_gpu = all(
        value["decode_tiles_lower"] is not None and
        value["decode_tiles_lower"] > 0
        for value in combined.values()
    )

    return {
        "by_rank": combined,
        "decode_ns": total_decode_ns,
        "elapsed_ns": finish - begin,
        "classified_tiles": total_classified,
        "work_on_each_gpu": work_on_each_gpu,
        "pool_accepted_work": None,
        "kernel_overlap_ns": None,
        "decode_tiles_lower": overall_lower,
        "elapsed_th_s": calendar_speed,
        "decode_th_s_lower": overall_speed,
    }
