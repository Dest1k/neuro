import statistics


def paired(rows):
    if type(rows) is not list or len(rows) != 16:
        raise ValueError

    required = (
        "mode",
        "matched",
        "prepare_ns",
        "command_ns",
        "decode_ns",
        "match_ns",
        "total_ns",
    )
    expected_modes = (
        "plain", "ids", "ids", "plain",
        "ids", "plain", "plain", "ids",
        "plain", "ids", "ids", "plain",
        "ids", "plain", "plain", "ids",
    )

    for index, row in enumerate(rows):
        if type(row) is not dict or len(row) != 7:
            raise ValueError
        for key in row:
            if type(key) is not str or key not in required:
                raise ValueError
        for key in required:
            if key not in row:
                raise ValueError

        mode = row["mode"]
        if type(mode) is not str or mode != expected_modes[index]:
            raise ValueError
        if row["matched"] is not True:
            raise ValueError

        prepare_ns = row["prepare_ns"]
        command_ns = row["command_ns"]
        decode_ns = row["decode_ns"]
        match_ns = row["match_ns"]
        total_ns = row["total_ns"]
        for value in (prepare_ns, command_ns, decode_ns, match_ns, total_ns):
            if type(value) is not int or value < 0:
                raise ValueError
        if total_ns <= 0 or total_ns != prepare_ns + command_ns + decode_ns + match_ns:
            raise ValueError

    deltas = []
    ab_differences = []
    ba_differences = []

    for pair in range(8):
        first = rows[pair * 2]
        second = rows[pair * 2 + 1]
        if first["mode"] == "plain":
            a_total = first["total_ns"]
            b_total = second["total_ns"]
            ab_differences.append(a_total - b_total)
        else:
            a_total = second["total_ns"]
            b_total = first["total_ns"]
            ba_differences.append(a_total - b_total)

        difference = a_total - b_total
        deltas.append(difference)

    return {
        "deltas": tuple(deltas),
        "ab_ns": statistics.median(ab_differences),
        "ba_ns": statistics.median(ba_differences),
        "median_ns": statistics.median(deltas),
        "wins": sum(1 for value in deltas if value > 0),
    }
