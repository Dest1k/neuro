# SPDX-License-Identifier: MIT
"""Attribute differences to calls per completion and elapsed time per call."""
from fractions import Fraction


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read_stages(block):
    if not isinstance(block, dict):
        raise ValueError("input must be a dict")
    for key in ("completed", "timers"):
        if key not in block:
            raise ValueError("input is missing " + key)

    completed = block["completed"]
    if not _is_int(completed) or completed <= 0:
        raise ValueError("completed must be a strictly positive integer")

    timers = block["timers"]
    if not isinstance(timers, dict) or not timers:
        raise ValueError("timers must be a nonempty dict")

    stages = {}
    for name, timer in timers.items():
        if not isinstance(name, str) or not name:
            raise ValueError("stage names must be nonempty strings")
        if not isinstance(timer, dict):
            raise ValueError("timer must be a dict")
        for key in ("calls", "total_ns"):
            if key not in timer:
                raise ValueError("timer is missing " + key)

        calls = timer["calls"]
        total_ns = timer["total_ns"]
        if not _is_int(calls) or calls <= 0:
            raise ValueError("calls must be a strictly positive integer")
        if not _is_int(total_ns) or total_ns < 0:
            raise ValueError("total_ns must be a nonnegative integer")
        stages[name] = (calls, total_ns)

    return completed, stages


def decompose(a, b):
    completed_a, stages_a = _read_stages(a)
    completed_b, stages_b = _read_stages(b)

    if set(stages_a) != set(stages_b):
        raise ValueError("stage name sets must match")

    result = {}
    for name in sorted(stages_a):
        calls_a, total_a = stages_a[name]
        calls_b, total_b = stages_b[name]

        fa = Fraction(calls_a, completed_a)
        fb = Fraction(calls_b, completed_b)
        ca = Fraction(total_a, calls_a * 1000)
        cb = Fraction(total_b, calls_b * 1000)

        frequency_us = (fb - fa) * (ca + cb) / 2
        cost_us = (cb - ca) * (fa + fb) / 2
        delta_us = fb * cb - fa * ca

        if frequency_us + cost_us != delta_us:
            raise ValueError("frequency and cost do not sum to delta")

        result[name] = {
            "frequency_us": frequency_us,
            "cost_us": cost_us,
            "delta_us": delta_us,
        }

    return result
