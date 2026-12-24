# SPDX-License-Identifier: MIT
"""Extract grouped progress from complete, verified client reports only."""


def counter_points(rows, start, end, total):
    if type(rows) is not list or not rows:
        raise ValueError("rows must be a nonempty list")
    if type(start) is not int or start < 0:
        raise ValueError("start must be a nonnegative integer")
    if type(end) is not int or end < 0:
        raise ValueError("end must be a nonnegative integer")
    if start >= end:
        raise ValueError("start must be less than end")
    if type(total) is not int or total <= 0:
        raise ValueError("total must be a strictly positive integer")

    previous_t = None
    last_c = 0
    any_c = False
    missing = 0
    points = []

    for row in rows:
        if type(row) is not list or len(row) != 2:
            raise ValueError("each row must be a two-item list")
        t, c = row

        if type(t) is not int or t < 0:
            raise ValueError("row times must be nonnegative integers")
        if t < start or t > end:
            raise ValueError("row times must lie within [start, end]")
        if previous_t is not None and t < previous_t:
            raise ValueError("row times must be nondecreasing")
        previous_t = t

        if c is None:
            missing += 1
            continue

        if type(c) is not int:
            raise ValueError("c must be an integer or None")
        if c < 0 or c > total:
            raise ValueError("c must be between zero and total")
        if c < last_c:
            raise ValueError("c must be nondecreasing even across gaps")

        any_c = True
        if c > last_c:
            points.append((t - start, c))
        last_c = c

    if not any_c:
        return "final_only", missing, None
    if missing > 0 or last_c < total:
        return "partial", missing, None
    return "continuous", missing, points
