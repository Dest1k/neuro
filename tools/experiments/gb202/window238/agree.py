def _record_stream(stream):
    if type(stream) is not tuple or len(stream) < 1 or len(stream) > 4096:
        raise ValueError

    maximum = (1 << 63) - 1
    previous_time = None
    previous_counter = 0

    for record in stream:
        if type(record) is not tuple or len(record) != 2:
            raise ValueError
        time, counter = record
        if type(time) is not int or time < 0 or time > maximum:
            raise ValueError
        if type(counter) is not int or counter < 0 or counter > maximum:
            raise ValueError
        if previous_time is not None and time < previous_time:
            raise ValueError
        if counter <= previous_counter:
            raise ValueError
        previous_time = time
        previous_counter = counter


def agree(a, b, c, d, limit):
    maximum = (1 << 63) - 1
    if type(limit) is not int or limit < 0 or limit > maximum:
        raise ValueError

    _record_stream(a)
    _record_stream(b)
    _record_stream(c)
    _record_stream(d)

    final_counter = a[-1][1]
    if b[-1][1] != final_counter:
        raise ValueError
    if c[-1][1] != final_counter:
        raise ValueError
    if d[-1][1] != final_counter:
        raise ValueError

    streams = (a, b, c, d)
    indexes = [0, 0, 0, 0]
    processed = 0

    both_above = 0
    both_below = 0
    opposite = 0
    min_sum = 0
    current_run = 0
    longest_run = 0

    while processed < final_counter:
        next_counter = streams[0][indexes[0]][1]
        for stream_index in range(1, 4):
            counter = streams[stream_index][indexes[stream_index]][1]
            if counter < next_counter:
                next_counter = counter

        length = next_counter - processed
        if length <= 0:
            raise ValueError

        time_a = streams[0][indexes[0]][0]
        time_b = streams[1][indexes[1]][0]
        time_c = streams[2][indexes[2]][0]
        time_d = streams[3][indexes[3]][0]

        x = time_b - time_a
        y = time_d - time_c

        if x > limit and y > limit:
            both_above += length
            smaller = x if x < y else y
            min_sum += length * smaller
            current_run += length
            if current_run > longest_run:
                longest_run = current_run
        else:
            current_run = 0

        if x < -limit and y < -limit:
            both_below += length
        if x * y < 0:
            opposite += length

        processed = next_counter
        if processed == final_counter:
            break

        for stream_index in range(4):
            if streams[stream_index][indexes[stream_index]][1] == processed:
                indexes[stream_index] += 1

    return both_above, both_below, opposite, min_sum, longest_run
