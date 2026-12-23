"""Exact symmetric decomposition of useful-rate differences."""

from fractions import Fraction


def rate_parts(a, b):
    """Split P_b - P_a into active-rate and active-duty effects.

    H is work per active second and D is the active fraction of elapsed
    time. The symmetric average of both decomposition orders assigns half
    of the interaction to each effect, so swapping a and b negates every
    returned value and the effects sum exactly to delta.
    """
    def read(measurement):
        if type(measurement) is not dict:
            raise ValueError("measurement must be a dict")
        for key in ("work", "active_ns", "elapsed_ns"):
            if key not in measurement:
                raise ValueError("incomplete measurement")
        work = measurement["work"]
        active_ns = measurement["active_ns"]
        elapsed_ns = measurement["elapsed_ns"]
        if type(work) is not int or work < 0:
            raise ValueError("work must be a non-negative exact int")
        if type(active_ns) is not int or active_ns <= 0:
            raise ValueError("active_ns must be a positive exact int")
        if type(elapsed_ns) is not int or elapsed_ns < active_ns:
            raise ValueError("elapsed_ns must be an exact int at least active_ns")
        rate = Fraction(work * 1_000_000_000, active_ns)
        duty = Fraction(active_ns, elapsed_ns)
        return rate, duty

    rate_a, duty_a = read(a)
    rate_b, duty_b = read(b)

    delta = rate_b * duty_b - rate_a * duty_a
    active_effect = (rate_b - rate_a) * (duty_a + duty_b) / 2
    duty_effect = (duty_b - duty_a) * (rate_a + rate_b) / 2
    return {
        "delta": delta,
        "active_effect": active_effect,
        "duty_effect": duty_effect,
    }
