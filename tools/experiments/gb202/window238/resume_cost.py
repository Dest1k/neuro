def resume_cost(row):
    if not isinstance(row, dict):
        raise ValueError("row must be a dict")

    main_keys = (
        "begin",
        "fresh_begin",
        "fresh_end",
        "ready",
        "check1",
        "extend",
        "check2",
        "send",
        "end",
    )
    required = main_keys + (
        "isolation_start",
        "isolation_end",
        "engine_start",
        "engine_end",
    )

    limit = (1 << 63) - 1
    for key in required:
        if key not in row:
            raise ValueError("missing required field " + key)
        value = row[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("timestamps must be integers")
        if value < 0 or value > limit:
            raise ValueError("timestamps must be in the uint63 range")

    begin = row["begin"]
    fresh_begin = row["fresh_begin"]
    fresh_end = row["fresh_end"]
    ready = row["ready"]
    check1 = row["check1"]
    extend = row["extend"]
    check2 = row["check2"]
    send = row["send"]
    end = row["end"]

    if not (
        begin <= fresh_begin <= fresh_end <= ready <= check1 <= extend
        <= check2 <= send <= end
    ):
        raise ValueError("main timestamps must be nondecreasing")

    isolation_start = row["isolation_start"]
    isolation_end = row["isolation_end"]
    engine_start = row["engine_start"]
    engine_end = row["engine_end"]

    if isolation_start > isolation_end or engine_start > engine_end:
        raise ValueError("parallel pairs must be ordered")
    if isolation_start < fresh_begin or isolation_end > fresh_end:
        raise ValueError("isolation pair must lie within fresh")
    if engine_start < fresh_begin or engine_end > fresh_end:
        raise ValueError("engine pair must lie within fresh")

    stages = (
        fresh_begin - begin,
        fresh_end - fresh_begin,
        ready - fresh_end,
        check1 - ready,
        extend - check1,
        check2 - extend,
        send - check2,
        end - send,
    )

    both_start = isolation_start if isolation_start > engine_start else engine_start
    both_end = isolation_end if isolation_end < engine_end else engine_end
    both = both_end - both_start if both_end > both_start else 0

    fresh_ns = fresh_end - fresh_begin
    isolation_ns = isolation_end - isolation_start
    engine_ns = engine_end - engine_start
    outside = fresh_ns - (isolation_ns + engine_ns - both)

    return {
        "stages": stages,
        "both": both,
        "outside": outside,
        "lead": isolation_end - engine_end,
        "total": end - begin,
    }
