def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _phase_lengths(lo, hi, body, first):
    if hi <= lo:
        return 0, 0, 0

    before_end = hi if hi < body else body
    before = before_end - lo if before_end > lo else 0

    middle_start = lo if lo > body else body
    middle_end = hi if hi < first else first
    middle = middle_end - middle_start if middle_end > middle_start else 0

    after_start = lo if lo > first else first
    after = hi - after_start if hi > after_start else 0

    return before, middle, after


def area(start, end, rows, body, first):
    if not _is_int(start) or start < 0:
        raise ValueError("start must be a nonnegative integer")
    if not _is_int(end) or end < 0:
        raise ValueError("end must be a nonnegative integer")
    if start >= end:
        raise ValueError("start must be less than end")
    if not _is_int(body) or body < 0:
        raise ValueError("body must be a nonnegative integer")
    if not _is_int(first) or first < 0:
        raise ValueError("first must be a nonnegative integer")
    if body > first:
        raise ValueError("body must not exceed first")
    if not isinstance(rows, list) or not rows:
        raise ValueError("rows must be a nonempty list")

    phase0, phase1, phase2 = _phase_lengths(start, end, body, first)
    delivered_area0 = 0
    delivered_area1 = 0
    delivered_area2 = 0

    delivered = 0
    cursor = start
    previous_time = None
    previous_units = 0

    for pair in rows:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError("each row must be a (time, units) pair")
        when, units = pair

        if not _is_int(when) or when < 0:
            raise ValueError("row times must be nonnegative integers")
        if not _is_int(units) or units < 0:
            raise ValueError("delivered units must be nonnegative integers")
        if when < start or when > end:
            raise ValueError("row times must lie within [start, end]")
        if previous_time is not None and when < previous_time:
            raise ValueError("row times must be nondecreasing")
        if units <= previous_units:
            raise ValueError("delivered units must strictly increase from zero")

        if when > cursor:
            d0, d1, d2 = _phase_lengths(cursor, when, body, first)
            delivered_area0 += delivered * d0
            delivered_area1 += delivered * d1
            delivered_area2 += delivered * d2

        delivered = units
        cursor = when
        previous_time = when
        previous_units = units

    if cursor < end:
        d0, d1, d2 = _phase_lengths(cursor, end, body, first)
        delivered_area0 += delivered * d0
        delivered_area1 += delivered * d1
        delivered_area2 += delivered * d2

    final_units = delivered
    return (
        final_units * phase0 - delivered_area0,
        final_units * phase1 - delivered_area1,
        final_units * phase2 - delivered_area2,
    )
