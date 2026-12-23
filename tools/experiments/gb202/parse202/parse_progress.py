def parse_progress(output):
    """Parse NPROG1 progress lines from bytes into integer triples."""
    if not isinstance(output, bytes):
        raise ValueError("output must be bytes")

    result = []
    previous_stamp = None
    previous_tiles = None
    prefix = b"NPROG1 "

    for line in output.splitlines():
        if not line.startswith(prefix):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise ValueError("NPROG1 line must contain exactly three integers")
        stamp = int(parts[1])
        tiles = int(parts[2])
        duty = int(parts[3])
        if stamp < 0 or tiles < 0 or duty < -2 or duty > 1000:
            raise ValueError("NPROG1 value is out of range")
        if previous_stamp is not None:
            if stamp <= previous_stamp:
                raise ValueError("stamp must strictly increase")
            if tiles < previous_tiles:
                raise ValueError("tiles must not decrease")
        previous_stamp = stamp
        previous_tiles = tiles
        result.append((stamp, tiles, duty))

    return result
