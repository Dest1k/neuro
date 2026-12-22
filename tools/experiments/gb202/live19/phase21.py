"""LIVE19 telemetry policy for the final matched GPU0 windows.

The operator sends held only after the coordinator confirms shutdown,
including process exit and an empty workload group. The monitor independently
checks all four compute lists and starts a fresh strict cycle.
"""

GAP = 250_000_000
RETIRING = 850_000_000


def observation_clock(last, end, retiring, release):
    if not retiring:
        return last, GAP
    if release is None:
        return end, RETIRING
    return release, GAP


def verify_cycles(hardware):
    """Validate the phase of the retained longest parallel sample."""
    if not __debug__:
        raise RuntimeError("checks disabled")
    keys = ("prehold_ns", "release_ns", "held_ns", "first_strict_end_ns",
            "retiring_gap_ns", "max_gap_ns", "split_ns")
    assert all(type(hardware[k]) is int and hardware[k] > 0 for k in keys)
    pre, release, held, end, gap, strict, duration = (hardware[k] for k in keys)
    assert pre < release < held <= end <= release + GAP
    assert gap <= RETIRING and strict <= GAP and end - release <= strict
    phases = hardware["phases"]
    transition, fresh = phases["retiring"], phases["held"]
    assert transition["end_ns"] == release and fresh["start_ns"] == held
    assert pre < transition["start_ns"] <= release and end <= fresh["end_ns"]
    assert transition["count"] > 0 and fresh["count"] > 0
    calls = hardware["intervals"]
    assert type(calls) is list and len(calls) == 26 and type(calls[0]) is int
    start = calls[0]
    if start == pre:
        assert start + duration < release and duration <= GAP
    elif start == held:
        assert start + duration == end and duration <= GAP
    else:
        assert transition["start_ns"] <= start < release
        assert start + duration <= release and duration <= gap
    for pair in calls[1:]:
        assert type(pair) is list and len(pair) == 2
        a, b = pair
        assert type(a) is type(b) is int and 0 <= a <= b <= duration
    return True
