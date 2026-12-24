def cutoff_cost(row):
    if not isinstance(row, dict):
        raise ValueError("row must be a dict")

    required = ("begin", "fresh_begin", "end")
    optional = ("fresh_end", "ready", "check1", "extend", "check2", "send")
    limit = (1 << 63) - 1

    for key in required:
        if key not in row:
            raise ValueError("missing required field " + key)

    present_optional = []
    gap_seen = False
    for key in optional:
        if key in row:
            if gap_seen:
                raise ValueError("optional fields must form an initial prefix")
            present_optional.append(key)
        else:
            gap_seen = True

    labels = [
        ("begin", row["begin"]),
        ("fresh_begin", row["fresh_begin"]),
    ]
    for key in present_optional:
        labels.append((key, row[key]))
    labels.append(("end", row["end"]))

    previous = None
    for name, value in labels:
        if type(value) is not int or value < 0 or value > limit:
            raise ValueError("timestamps must be integers in the uint63 range")
        if previous is not None and value < previous:
            raise ValueError("timestamps must be nondecreasing")
        previous = value

    passed = labels[:-1]
    steps = tuple(
        passed[index][1] - passed[index - 1][1]
        for index in range(1, len(passed))
    )

    last_name = passed[-1][0]
    last_value = passed[-1][1]
    end = labels[-1][1]
    begin = labels[0][1]

    return {
        "last": last_name,
        "steps": steps,
        "unassigned": end - last_value,
        "elapsed": end - begin,
    }
