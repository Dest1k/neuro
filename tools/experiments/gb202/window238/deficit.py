def _read(rows):
    if type(rows) is not list or not rows:
        raise ValueError

    limit = (1 << 63) - 1
    previous_time = None
    previous_count = None

    for pair in rows:
        if type(pair) is not tuple or len(pair) != 2:
            raise ValueError
        time, count = pair
        if type(time) is not int or time < 0 or time > limit:
            raise ValueError
        if type(count) is not int or count < 0 or count > limit:
            raise ValueError
        if previous_time is not None and time <= previous_time:
            raise ValueError
        if previous_count is not None and count < previous_count:
            raise ValueError
        previous_time = time
        previous_count = count


def deficit(a, b):
    _read(a)
    _read(b)

    if a[-1][1] <= 0 or a[-1][1] != b[-1][1]:
        raise ValueError

    i = 0
    j = 0
    current_time = 0
    value_a = 0
    value_b = 0

    integral_a = 0
    integral_b = 0
    duration_a = 0
    max_a_minus_b = 0

    while i < len(a) or j < len(b):
        if i < len(a) and (j >= len(b) or a[i][0] < b[j][0]):
            next_time = a[i][0]
        else:
            next_time = b[j][0]

        width = next_time - current_time
        if width > 0:
            difference = value_a - value_b
            if difference > 0:
                integral_a += difference * width
                duration_a += width
                if difference > max_a_minus_b:
                    max_a_minus_b = difference
            elif difference < 0:
                integral_b += (-difference) * width

        if i < len(a) and a[i][0] == next_time:
            value_a = a[i][1]
            i += 1
        if j < len(b) and b[j][0] == next_time:
            value_b = b[j][1]
            j += 1

        current_time = next_time

    return integral_a, integral_b, duration_a, max_a_minus_b
