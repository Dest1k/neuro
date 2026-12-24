def visits(total, ready, loops, read, parse, sleep):
    limit = (1 << 63) - 1

    for value in (total, ready, loops):
        if type(value) is not int or value < 0 or value > limit:
            raise ValueError
    if loops < 1:
        raise ValueError

    for triple in (read, parse, sleep):
        if type(triple) is not tuple or len(triple) != 3:
            raise ValueError
        for value in triple:
            if type(value) is not int or value < 0 or value > limit:
                raise ValueError
        calls, elapsed, byte_count = triple
        if calls == 0 and (elapsed != 0 or byte_count != 0):
            raise ValueError

    read_calls, read_ns, read_bytes = read
    parse_calls, parse_ns, parse_bytes = parse
    sleep_calls, sleep_ns, sleep_bytes = sleep

    if read_calls != parse_calls:
        raise ValueError
    if sleep_calls != loops - 1:
        raise ValueError
    if sleep_bytes != 0:
        raise ValueError

    total_visits = read_calls
    if total_visits < loops + 3 or total_visits > 4 * loops:
        raise ValueError
    if parse_bytes > read_bytes:
        raise ValueError

    residual = total - ready - read_ns - parse_ns - sleep_ns
    if residual < 0:
        raise ValueError

    excluded_bytes = read_bytes - parse_bytes
    deficit = 4 * loops - total_visits
    previous_loops = loops - 1

    if deficit < previous_loops:
        minimum = previous_loops - deficit
    else:
        minimum = 0
    maximum = previous_loops - (deficit + 2) // 3

    return residual, excluded_bytes, minimum, maximum
