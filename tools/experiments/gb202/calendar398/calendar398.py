# SPDX-License-Identifier: MIT
"""Exact offline break-even arithmetic for verified decode coverage. No I/O."""
from fractions import Fraction


NS = 1_000_000_000


def _ns(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name)
    return value


def _work(value, name):
    if type(value) is bool or type(value) not in (int, float, Fraction):
        raise ValueError(name)
    try:
        result = Fraction(str(value))
    except (ValueError, OverflowError) as error:
        raise ValueError(name) from error
    if result < 0:
        raise ValueError(name)
    return result


def union_ns(intervals):
    pairs = []
    for start, end in intervals:
        _ns(start, "interval start")
        _ns(end, "interval end")
        if start >= end:
            raise ValueError("expected a nonempty half-open interval")
        pairs.append((start, end))
    merged = []
    for start, end in sorted(pairs):
        if merged and start <= merged[-1][1]:
            previous = merged.pop()
            merged.append((previous[0], max(previous[1], end)))
        else:
            merged.append((start, end))
    return sum(end - start for start, end in merged)


def resume_work(gaps_ns, resume_ns, active_rate):
    _ns(resume_ns, "resume_ns")
    rate = _work(active_rate, "active_rate")
    useful_ns = 0
    for gap_ns in gaps_ns:
        _ns(gap_ns, "gap_ns")
        useful_ns += max(0, gap_ns - resume_ns)
    return rate * Fraction(useful_ns, NS)


def required_decode_rate(*, hold_gap_work, partial_gap_work, verified_decode_ns,
                         hold_busy_work=0, partial_busy_work=0,
                         extra_partial_cost_work=0):
    values = {
        "hold_gap_work": hold_gap_work,
        "partial_gap_work": partial_gap_work,
        "hold_busy_work": hold_busy_work,
        "partial_busy_work": partial_busy_work,
        "extra_partial_cost_work": extra_partial_cost_work,
    }
    work = {name: _work(value, name) for name, value in values.items()}
    _ns(verified_decode_ns, "verified_decode_ns")
    deficit = (work["hold_gap_work"] + work["hold_busy_work"]
               - work["partial_gap_work"] - work["partial_busy_work"]
               + work["extra_partial_cost_work"])
    deficit = max(0, deficit)
    if verified_decode_ns == 0:
        return None if deficit > 0 else Fraction(0)
    return deficit * NS / verified_decode_ns
