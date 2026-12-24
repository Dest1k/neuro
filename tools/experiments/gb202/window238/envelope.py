def _timestamp(value):
    if type(value) is not int or value < 0 or value > (1 << 63) - 1:
        raise ValueError
    return value


def envelope(rows):
    if type(rows) is not tuple or len(rows) != 2:
        raise ValueError

    for row in rows:
        if type(row) is not tuple or len(row) != 5:
            raise ValueError
        previous = None
        for value in row:
            value = _timestamp(value)
            if previous is not None and value < previous:
                raise ValueError
            previous = value

    body0 = rows[0][1]
    body1 = rows[1][1]
    if body0 == body1:
        body_order = None
    elif body0 < body1:
        body_order = (0, 1)
    else:
        body_order = (1, 0)

    finish0 = rows[0][4]
    finish1 = rows[1][4]
    greatest_finish = finish0 if finish0 > finish1 else finish1
    finishers = tuple(
        index for index in (0, 1)
        if rows[index][4] == greatest_finish
    )

    first0 = rows[0][2]
    first1 = rows[1][2]
    last0 = rows[0][3]
    last1 = rows[1][3]
    overlap_start = first0 if first0 > first1 else first1
    overlap_end = last0 if last0 < last1 else last1
    content_overlap = overlap_end - overlap_start if overlap_end > overlap_start else 0

    start0 = rows[0][0]
    start1 = rows[1][0]
    first_start = start0 if start0 < start1 else start1
    wall = greatest_finish - first_start

    parts = None
    if body0 != body1:
        last_sender = 0 if body0 > body1 else 1
        if last_sender in finishers:
            first_body = body1 if body0 > body1 else body0
            last_body = body0 if body0 > body1 else body1
            sender = rows[last_sender]
            parts = (
                first_body - first_start,
                last_body - first_body,
                sender[2] - last_body,
                sender[3] - sender[2],
                sender[4] - sender[3],
            )

    return {
        "body_order": body_order,
        "finishers": finishers,
        "content_overlap": content_overlap,
        "wall": wall,
        "parts": parts,
    }
