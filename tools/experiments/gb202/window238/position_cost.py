def position_cost(rows):
    if not isinstance(rows, list) or len(rows) != 12:
        raise ValueError("rows must be a list of exactly twelve records")

    expected_modes = ("plain", "library", "library", "plain")
    limit = (1 << 63) - 1
    times = []

    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("each row must be a dict")
        if "mode" not in row or row["mode"] != expected_modes[index % 4]:
            raise ValueError("rows must follow the plain/library/library/plain order three times")
        if "matched" not in row or row["matched"] is not True:
            raise ValueError("matched must be strictly True")
        if "listed_ns" not in row or "match_ns" not in row:
            raise ValueError("missing listed_ns or match_ns")

        listed_ns = row["listed_ns"]
        match_ns = row["match_ns"]
        for value in (listed_ns, match_ns):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("listed_ns and match_ns must be integers")
            if value < 0 or value > limit:
                raise ValueError("listed_ns and match_ns must be in the uint63 range")

        times.append(listed_ns + match_ns)

    ab = []
    ba = []
    repeat = []
    positions = [[], [], [], []]

    for block in range(3):
        base = block * 4
        ab.append(times[base] - times[base + 1])
        ba.append(times[base + 3] - times[base + 2])
        repeat.append(times[base + 1] - times[base + 2])
        for position in range(4):
            positions[position].append(times[base + position])

    medians = tuple(sorted(values)[1] for values in positions)

    return {
        "ab": tuple(ab),
        "ba": tuple(ba),
        "repeat": tuple(repeat),
        "positions": medians,
    }
