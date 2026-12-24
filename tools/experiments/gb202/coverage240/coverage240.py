def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def gaps(start, end, intervals):
    if not _is_int(start) or start < 0:
        raise ValueError("start must be a nonnegative integer")
    if not _is_int(end) or end < 0:
        raise ValueError("end must be a nonnegative integer")
    if start >= end:
        raise ValueError("start must be less than end")
    if not isinstance(intervals, list):
        raise ValueError("intervals must be a list")

    clipped = []
    for pair in intervals:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError("each interval must be an (a, b) pair")
        a, b = pair
        if not _is_int(a) or a < 0:
            raise ValueError("interval start must be a nonnegative integer")
        if not _is_int(b) or b < 0:
            raise ValueError("interval end must be a nonnegative integer")
        if a >= b:
            raise ValueError("each interval must satisfy a < b")

        left = a if a > start else start
        right = b if b < end else end
        if left < right:
            clipped.append((left, right))

    clipped.sort()

    result = []
    cursor = start
    for left, right in clipped:
        if right <= cursor:
            continue
        if left > cursor:
            result.append((cursor, left))
        cursor = right

    if cursor < end:
        result.append((cursor, end))

    return result
