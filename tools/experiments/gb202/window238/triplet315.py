def _upper_median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def _summary(values):
    ordered = sorted(values)
    count = len(ordered)
    rank = (95 * count + 99) // 100
    p95 = ordered[rank - 1]
    wins = 0
    for value in values:
        if value > 0:
            wins += 1
    return ordered[count // 2], p95, wins


def triplet(rows):
    if type(rows) is not tuple or len(rows) < 6 or len(rows) > 6000:
        raise ValueError
    if len(rows) % 6 != 0:
        raise ValueError

    limit = (1 << 63) - 1
    pairs = ((0, 1), (0, 2), (1, 2))
    wait_deltas = [[], [], []]
    total_deltas = [[], [], []]
    wait_earlier = [[], [], []]
    wait_later = [[], [], []]
    total_earlier = [[], [], []]
    total_later = [[], [], []]
    seen = set()

    for row_index, row in enumerate(rows):
        if row_index % 6 == 0:
            seen = set()
        if type(row) is not tuple or len(row) != 3:
            raise ValueError

        wait_by_method = [None, None, None]
        total_by_method = [0, 0, 0]
        position_by_method = [0, 0, 0]
        pattern = [0, 0, 0]

        for position in range(3):
            measurement = row[position]
            if type(measurement) is not tuple or len(measurement) != 3:
                raise ValueError
            method, wait, total = measurement
            for value in (method, wait, total):
                if type(value) is not int or value < 0 or value > limit:
                    raise ValueError
            if method > 2:
                raise ValueError
            if wait > total:
                raise ValueError
            if wait_by_method[method] is not None:
                raise ValueError

            wait_by_method[method] = wait
            total_by_method[method] = total
            position_by_method[method] = position
            pattern[position] = method

        permutation = (pattern[0], pattern[1], pattern[2])
        if permutation in seen:
            raise ValueError
        seen.add(permutation)
        if row_index % 6 == 5 and len(seen) != 6:
            raise ValueError

        for pair_index, (first, second) in enumerate(pairs):
            wait_delta = wait_by_method[first] - wait_by_method[second]
            total_delta = total_by_method[first] - total_by_method[second]
            wait_deltas[pair_index].append(wait_delta)
            total_deltas[pair_index].append(total_delta)

            if position_by_method[first] < position_by_method[second]:
                wait_earlier[pair_index].append(wait_delta)
                total_earlier[pair_index].append(total_delta)
            else:
                wait_later[pair_index].append(wait_delta)
                total_later[pair_index].append(total_delta)

    result = []
    for pair_index in range(3):
        wait_median, wait_p95, wait_wins = _summary(wait_deltas[pair_index])
        total_median, total_p95, total_wins = _summary(total_deltas[pair_index])
        result.append(
            (
                (
                    wait_median,
                    wait_p95,
                    wait_wins,
                    _upper_median(wait_earlier[pair_index]),
                    _upper_median(wait_later[pair_index]),
                ),
                (
                    total_median,
                    total_p95,
                    total_wins,
                    _upper_median(total_earlier[pair_index]),
                    _upper_median(total_later[pair_index]),
                ),
            )
        )

    return tuple(result)
