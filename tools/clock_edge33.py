"""Offline diagnostic timing only. Never grants clock or GPU admission."""

# Each mark is a cumulative TimeSpan tick count since TCP acceptance.
MARKS = (
    "read",
    "frame",
    "profile",
    "dns",
    "open",
    "sent",
    "reply",
    "validated",
    "written",
    "closed",
)


def split_ticks(marks):
    """Split completed stages. Keep partial failure time apart from cleanup."""
    allowed = {*MARKS, "failed"}
    if not marks or not set(marks) <= allowed:
        raise ValueError("unknown or missing timing marks")
    if any(type(n) is not int or n < 0 for n in marks.values()):
        raise ValueError("invalid tick count")
    result = {}
    last = 0
    gap = False
    for name in MARKS[:-1]:
        if name not in marks:
            gap = True
            result[name] = None
            continue
        if gap or marks[name] < last:
            raise ValueError("missing or reversed boundary")
        result[name] = 100 * (marks[name] - last)
        last = marks[name]
    if "failed" in marks:
        if marks["failed"] < last:
            raise ValueError("reversed failure")
        result["partial"] = 100 * (marks["failed"] - last)
        last = marks["failed"]
    elif gap:
        raise ValueError("incomplete exchange without failure mark")
    result["closed"] = None
    if "closed" in marks:
        if marks["closed"] < last:
            raise ValueError("reversed cleanup")
        result["closed"] = 100 * (marks["closed"] - last)
    return result


def required_savings(rtt_ns, hi_ns):
    """Lower bounds for the two upper limits, with other terms held fixed.

    Only time saved before source reception can reduce the upper offset
    bound. Time saved after reception can still reduce total round-trip time.
    No assumption about the sign, freshness, lower limit or next exchange.
    """
    if type(rtt_ns) is not int or type(hi_ns) is not int or rtt_ns <= 0:
        raise ValueError("expected integer nanoseconds and positive RTT")
    return {
        "total_ns": max(0, rtt_ns - 460_000_000),
        "before_source_ns": max(0, hi_ns - 1_000_000_000),
    }
