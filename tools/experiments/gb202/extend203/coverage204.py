def hold_until(samples, edge, tiles, limit=200000000):
    """Return the inclusive interval of integer t > edge that holds the phase."""
    if type(edge) is not int or edge <= 0:
        raise ValueError("edge must be a positive int")
    if type(tiles) is not int or tiles <= 0:
        raise ValueError("tiles must be a positive int")
    if type(limit) is not int or limit <= 0:
        raise ValueError("limit must be a positive int")
    if type(samples) is not list:
        raise ValueError("samples must be a list")

    previous_stamp = None
    previous_n = None
    for item in samples:
        if type(item) is not tuple or len(item) != 3:
            raise ValueError("each sample must be a triple tuple")
        stamp = item[0]
        count = item[1]
        duty = item[2]
        if (type(stamp) is not int or type(count) is not int or type(duty) is not int or
                stamp < 0 or count < 0 or duty < -2 or duty > 1000):
            raise ValueError("sample values are invalid")
        if previous_stamp is not None:
            if stamp <= previous_stamp:
                raise ValueError("stamps must strictly increase")
            if count < previous_n:
                raise ValueError("n must not decrease")
        previous_stamp = stamp
        previous_n = count

    seen = 0
    previous_good_stamp = None
    valid_start = None

    for item in samples:
        stamp = item[0]
        count = item[1]
        duty = item[2]
        if stamp < edge:
            continue

        if seen == 0:
            seen = 1
            if stamp - edge > limit or count != tiles or duty != 0:
                return None
            previous_good_stamp = stamp
        elif seen == 1:
            seen = 2
            if stamp - previous_good_stamp > limit or count != tiles or duty != 0:
                return None
            valid_start = stamp + 1
            previous_good_stamp = stamp
        else:
            gap = stamp - previous_good_stamp
            if gap > limit:
                return (valid_start, previous_good_stamp + limit)
            if count != tiles or duty != 0:
                return (valid_start, stamp)
            previous_good_stamp = stamp

    if valid_start is None:
        return None
    return (valid_start, previous_good_stamp + limit)
