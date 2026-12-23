"""Accepted-work rates with explicit input bounds and an optional Poisson model."""
from fractions import Fraction
from math import ceil, isfinite, sqrt
from statistics import NormalDist

NS = 1_000_000_000


def _count(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name + " must be a nonnegative exact integer")
    return value


def _duration(value, name="duration_ns"):
    if type(value) is not int or value <= 0:
        raise ValueError(name + " must be a positive exact integer")
    return value


def work_rate(accepted_difficulty, duration_ns):
    """Observed accepted difficulty per second, not a displayed hashrate."""
    _count(accepted_difficulty, "accepted_difficulty")
    _duration(duration_ns)
    return Fraction(accepted_difficulty * NS, duration_ns)


def rate_bounds(work_lo, work_hi, duration_lo_ns, duration_hi_ns):
    """Deterministic extrema from independent work and duration bounds."""
    _count(work_lo, "work_lo")
    _count(work_hi, "work_hi")
    _duration(duration_lo_ns, "duration_lo_ns")
    _duration(duration_hi_ns, "duration_hi_ns")
    if work_lo > work_hi or duration_lo_ns > duration_hi_ns:
        raise ValueError("unordered bounds")
    return (work_rate(work_lo, duration_hi_ns), work_rate(work_hi, duration_lo_ns))


def _confidence(confidence):
    if type(confidence) not in (int, float) or type(confidence) is bool:
        raise ValueError("invalid confidence")
    if not isfinite(confidence) or not 0 < confidence < 1:
        raise ValueError("invalid confidence")
    return NormalDist().inv_cdf((1 + confidence) / 2)


def wilson_count_bounds(count, confidence=0.95):
    """Approximate Poisson count bounds; this is not an exact coverage guarantee."""
    _count(count, "count")
    z = _confidence(confidence)
    radius = z * sqrt(count + z * z / 4)
    center = count + z * z / 2
    return max(0., center - radius), center + radius


def fixed_difficulty_rate(count, difficulty, duration_ns, confidence=0.95):
    """Observed rate and approximate model bounds for one fixed-difficulty segment."""
    _count(count, "count")
    if type(difficulty) is not int or difficulty <= 0:
        raise ValueError("difficulty must be a positive exact integer")
    _duration(duration_ns)
    lo, hi = wilson_count_bounds(count, confidence)
    scale = difficulty * NS / duration_ns
    return dict(observed=work_rate(count * difficulty, duration_ns),
                model="poisson-wilson-approximate",
                model_bounds=(lo * scale, hi * scale), confidence=confidence)


def required_count(relative_half_width, confidence=0.95):
    """Planning count for the same Wilson model, not a promise about future shares."""
    if (type(relative_half_width) not in (int, float) or type(relative_half_width) is bool
            or not isfinite(relative_half_width) or relative_half_width <= 0):
        raise ValueError("relative_half_width must be positive and finite")
    z = _confidence(confidence)
    root = z * z * (1 + sqrt(1 + relative_half_width**2)) / (2 * relative_half_width**2)
    return max(1, ceil(root))


def choose(candidate_bounds, baseline_bounds):
    """Choose only disjoint deterministic intervals; overlap is indeterminate."""
    for bounds in (candidate_bounds, baseline_bounds):
        if (type(bounds) not in (tuple, list) or len(bounds) != 2
                or any(type(value) not in (int, float, Fraction) or type(value) is bool
                       or not isfinite(value) or value < 0 for value in bounds)
                or bounds[0] > bounds[1]):
            raise ValueError("invalid rate bounds")
    candidate_lo, candidate_hi = candidate_bounds
    baseline_lo, baseline_hi = baseline_bounds
    if candidate_lo > baseline_hi:
        return "candidate"
    if baseline_lo > candidate_hi:
        return "baseline"
    return "indeterminate"
