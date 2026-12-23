"""Offline LIST92 invariant for fresh full-list readback. Never runs nft or grants."""


def validate_fresh_listing(expected, actual, *, attempt_start_ns, obtained_ns, used_ns, until_ns):
    times = (attempt_start_ns, obtained_ns, used_ns, until_ns)
    if any(type(value) is not int for value in times):
        raise ValueError("invalid listing time")
    if not 0 <= attempt_start_ns <= obtained_ns <= used_ns < until_ns:
        raise ValueError("old, expired or invalid listing time")
    if actual != expected:
        raise ValueError("full readback mismatch")
    return actual
