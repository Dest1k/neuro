def _timestamp(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("timestamps must be integers")
    if value < 0 or value > (1 << 63) - 1:
        raise ValueError("timestamps must be in the uint63 range")
    return value


def drain_cost(row):
    if not isinstance(row, dict):
        raise ValueError("row must be a dict")

    required = ("launch_ns", "readable_ns", "listed_ns", "match_ns", "matched")
    for key in required:
        if key not in row:
            raise ValueError("missing required field " + key)

    launch_ns = _timestamp(row["launch_ns"])
    readable_ns = _timestamp(row["readable_ns"])
    listed_ns = _timestamp(row["listed_ns"])
    match_ns = _timestamp(row["match_ns"])
    matched = row["matched"]
    if type(matched) is not bool:
        raise ValueError("matched must be a strict bool")

    has_last_data = "last_data_ns" in row
    has_eof = "eof_ns" in row
    if has_last_data != has_eof:
        raise ValueError("last_data_ns and eof_ns must be present together")

    if has_last_data:
        last_data_ns = _timestamp(row["last_data_ns"])
        eof_ns = _timestamp(row["eof_ns"])
        if not (launch_ns <= readable_ns <= last_data_ns <= eof_ns <= listed_ns):
            raise ValueError("timestamps must be nondecreasing")
        data = last_data_ns - readable_ns
        drain = eof_ns - last_data_ns
        reap = listed_ns - eof_ns
    else:
        if not (launch_ns <= readable_ns <= listed_ns):
            raise ValueError("timestamps must be nondecreasing")
        data = None
        drain = None
        reap = None

    return {
        "launch": launch_ns,
        "wait": readable_ns - launch_ns,
        "tail": listed_ns - readable_ns,
        "data": data,
        "drain": drain,
        "reap": reap,
        "check": match_ns,
        "total": listed_ns + match_ns,
        "matched": matched,
    }
