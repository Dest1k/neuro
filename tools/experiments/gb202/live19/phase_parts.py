from fractions import Fraction


def phase_parts(work_a, a, work_b, b):
    """Split the duty-rate effect into the seven inactive phase parts."""
    if type(work_a) is not int or work_a < 0 or type(work_b) is not int or work_b < 0:
        raise ValueError("work values must be non-negative ints")

    keys = (
        "startup", "active", "pre_gap", "demand_idle",
        "grant_wait", "readmit", "exit", "join",
    )
    required = set(keys)
    if type(a) is not dict or len(a) != 8 or set(a) != required:
        raise ValueError("a must have exactly the eight phase keys")
    if type(b) is not dict or len(b) != 8 or set(b) != required:
        raise ValueError("b must have exactly the eight phase keys")

    for phases in (a, b):
        for key in keys:
            value = phases[key]
            if type(value) is not int or value < 0:
                raise ValueError("phase durations must be non-negative ints")
        if phases["active"] <= 0:
            raise ValueError("active must be positive")

    total_a = sum(a[key] for key in keys)
    total_b = sum(b[key] for key in keys)
    rate_a = Fraction(work_a * (10 ** 9), a["active"])
    rate_b = Fraction(work_b * (10 ** 9), b["active"])
    average_rate = (rate_a + rate_b) / 2

    inactive = (
        "startup", "pre_gap", "demand_idle",
        "grant_wait", "readmit", "exit", "join",
    )
    result = {}
    for key in inactive:
        share_a = Fraction(a[key], total_a)
        share_b = Fraction(b[key], total_b)
        result[key] = (share_a - share_b) * average_rate
    return result
