def duty_map(marks):
    """Split the full interval into non-overlapping duty phases."""
    required = {
        "begin", "warm", "request", "done", "settled",
        "grant", "resume", "final", "stop", "end",
    }
    if type(marks) is not dict or len(marks) != 10 or set(marks) != required:
        raise ValueError("marks must have exactly the ten required keys")

    begin = marks["begin"]
    warm = marks["warm"]
    request = marks["request"]
    done = marks["done"]
    settled = marks["settled"]
    grant = marks["grant"]
    resume = marks["resume"]
    final = marks["final"]
    stop = marks["stop"]
    end = marks["end"]

    values = (begin, warm, request, done, settled, grant, resume, final, stop, end)
    for value in values:
        if type(value) is not int or value < 0:
            raise ValueError("marks must be non-negative ints")

    if not (begin <= warm < done <= settled <= grant <= resume < final <= stop <= end):
        raise ValueError("marks are out of order")
    if not (warm <= request <= settled):
        raise ValueError("request is outside warm..settled")

    result = {
        "startup": warm - begin,
        "active": (done - warm) + (final - resume),
        "pre_gap": max(0, request - done),
        "demand_idle": settled - max(done, request),
        "grant_wait": grant - settled,
        "readmit": resume - grant,
        "exit": stop - final,
        "join": end - stop,
    }
    if sum(result.values()) != end - begin:
        raise ValueError("phases do not cover end - begin")
    return result
