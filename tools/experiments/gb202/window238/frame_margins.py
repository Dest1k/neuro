def _timestamp(value):
    if type(value) is not int or value < 0 or value > (1 << 63) - 1:
        raise ValueError
    return value


def frame_margins(hold, fresh, frame, until, writes):
    hold = _timestamp(hold)
    fresh = _timestamp(fresh)
    frame = _timestamp(frame)
    if not (hold <= fresh <= frame):
        raise ValueError

    if until is not None:
        until = _timestamp(until)

    if type(writes) is not tuple or len(writes) > 4:
        raise ValueError

    previous_end = None
    for index, write in enumerate(writes):
        if type(write) is not tuple or len(write) != 2:
            raise ValueError
        start, end = write
        start = _timestamp(start)
        end = _timestamp(end)
        if end < start:
            raise ValueError
        if index == 0:
            if start < frame:
                raise ValueError
        elif start < previous_end:
            raise ValueError
        previous_end = end

    boundary0 = hold + 350000000
    boundary1 = fresh + 200000000
    boundary2 = frame + 200000000
    known_boundaries = [boundary0, boundary1, boundary2]
    if until is not None:
        known_boundaries.append(until)

    smallest = known_boundaries[0]
    for boundary in known_boundaries[1:]:
        if boundary < smallest:
            smallest = boundary
    limiting_known = tuple(
        index for index, boundary in enumerate(known_boundaries)
        if boundary == smallest
    )

    rows = []
    first_late = None
    for rank, write in enumerate(writes):
        end = write[1]
        if until is None:
            row = (boundary0 - end, boundary1 - end, boundary2 - end, None)
        else:
            row = (
                boundary0 - end,
                boundary1 - end,
                boundary2 - end,
                until - end,
            )
        rows.append(row)

        if first_late is None:
            for margin in row:
                if margin is not None and margin <= 0:
                    first_late = rank
                    break

    return {
        "rows": tuple(rows),
        "limiting_known": limiting_known,
        "first_late": first_late,
        "missing": 4 - len(writes),
        "until_known": until is not None,
    }
