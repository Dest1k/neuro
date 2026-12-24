def _timestamp(value):
    if type(value) is not int or value < 0 or value > (1 << 63) - 1:
        raise ValueError
    return value


def margins(hold, frame, fresh, until, writes):
    hold = _timestamp(hold)
    frame = _timestamp(frame)
    fresh = _timestamp(fresh)
    until = _timestamp(until)
    if not (hold <= frame <= fresh):
        raise ValueError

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
            if start < fresh:
                raise ValueError
        elif start < previous_end:
            raise ValueError
        previous_end = end

    boundaries = (
        hold + 350000000,
        frame + 200000000,
        fresh + 200000000,
        until,
    )

    smallest = boundaries[0]
    for boundary in boundaries[1:]:
        if boundary < smallest:
            smallest = boundary
    limiting = tuple(
        index for index, boundary in enumerate(boundaries)
        if boundary == smallest
    )

    rows = []
    first_late = None
    for rank, write in enumerate(writes):
        end = write[1]
        row = tuple(boundary - end for boundary in boundaries)
        rows.append(row)
        if first_late is None:
            for margin in row:
                if margin <= 0:
                    first_late = rank
                    break

    return {
        "rows": tuple(rows),
        "limiting": limiting,
        "first_late": first_late,
        "missing": 4 - len(writes),
    }
