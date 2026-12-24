def advance(parse, previous, raw, edge):
    if type(raw) is not bytes:
        raise ValueError
    if type(edge) is not int or edge < 0:
        raise ValueError

    if previous is not None:
        previous_raw = previous[0]
        if previous[1] != edge or not raw.startswith(previous_raw):
            raise ValueError

        if previous_raw.endswith(b"\n"):
            records = parse(raw[len(previous_raw):])
            last_stamp = previous[2]
            last_tiles = previous[3]
            count = previous[4]

            if records:
                first_stamp = records[0][0]
                first_tiles = records[0][1]
                if last_stamp is not None:
                    if first_stamp <= last_stamp or first_tiles < last_tiles:
                        raise ValueError
                for stamp, tiles, duty in records:
                    if stamp >= edge:
                        count += 1
                last_stamp = records[-1][0]
                last_tiles = records[-1][1]

            return raw, edge, last_stamp, last_tiles, count

    records = parse(raw)
    last_stamp = None
    last_tiles = None
    count = 0

    for stamp, tiles, duty in records:
        if stamp >= edge:
            count += 1
        last_stamp = stamp
        last_tiles = tiles

    return raw, edge, last_stamp, last_tiles, count
