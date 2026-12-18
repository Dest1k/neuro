"""Extract launch-time observer samples from a completed monotonic trace.

Run after capture and before computing the launch record's digest. The caller
retains the complete trace for monitoring after release. No timestamps are
reconstructed and the original bound timestamp remains a separate field.
"""

LAUNCH_NS = 100_000_000


def launch_pulses(start_ns, bound_ns, pulses_ns, *, observed_ns):
    """Select all samples after the binding message and before the launch deadline."""
    if type(start_ns) is not int or type(bound_ns) is not int or start_ns <= 0:
        raise ValueError("invalid monotonic timestamp")
    if type(observed_ns) is not int or observed_ns <= bound_ns:
        raise ValueError("invalid upper bound on exit")
    deadline = start_ns + LAUNCH_NS
    if not start_ns < bound_ns < deadline:
        raise ValueError("binding outside launch budget")
    if type(pulses_ns) not in (tuple, list):
        raise ValueError("expected recorded timestamps")
    previous = bound_ns
    selected = []
    for stamp in pulses_ns:
        if type(stamp) is not int or not previous < stamp < observed_ns:
            raise ValueError("timestamps must strictly increase between binding and observed exit")
        if stamp < deadline:
            selected.append(stamp)
        previous = stamp
    return selected


def verify_launch_pulses(start_ns, bound_ns, pulses_ns, *, observed_ns, recorded_ns):
    """Check a decoded launch record against a separately retained full trace.

    The caller must bind both inputs to the same observation. This check cannot
    identify a sample already missing from both sources.
    """
    expected = launch_pulses(start_ns, bound_ns, pulses_ns, observed_ns=observed_ns)
    if (type(recorded_ns) is not list
            or any(type(stamp) is not int for stamp in recorded_ns)
            or recorded_ns != expected):
        raise ValueError("launch record does not match the full pulse trace")
