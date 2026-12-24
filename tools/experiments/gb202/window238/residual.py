def residual(edges, stages):
    maximum = (1 << 63) - 1

    if type(edges) is not tuple or len(edges) != 4:
        raise ValueError
    for value in edges:
        if type(value) is not int or value < 0 or value > maximum:
            raise ValueError
    if edges[0] > edges[1] or edges[1] > edges[2] or edges[2] > edges[3]:
        raise ValueError

    if type(stages) is not tuple or len(stages) != 2:
        raise ValueError

    expected = (
        ((1, 1), (2, 4), (3, 4), (4, 4), (5, 4), (6, 1), (9, 1)),
        ((1, 1), (3, 4), (5, 4), (6, 2), (7, 8), (8, 1)),
    )
    walls = []
    threads = []
    wall_totals = []
    thread_totals = []

    for stage_index in range(2):
        stage = stages[stage_index]
        if type(stage) is not tuple:
            raise ValueError
        expected_rows = expected[stage_index]
        if len(stage) != len(expected_rows):
            raise ValueError

        wall_by_tag = [0] * 10
        thread_by_tag = [0] * 10
        wall_total = 0
        thread_total = 0

        for row_index, row in enumerate(stage):
            if type(row) is not tuple or len(row) != 4:
                raise ValueError
            tag, calls, wall, thread = row
            for value in (tag, calls, wall, thread):
                if type(value) is not int or value < 0 or value > maximum:
                    raise ValueError

            expected_tag, expected_calls = expected_rows[row_index]
            if tag != expected_tag or calls != expected_calls:
                raise ValueError

            wall_by_tag[tag] = wall
            thread_by_tag[tag] = thread
            wall_total += wall
            thread_total += thread

        if stage_index == 0:
            interval = edges[1] - edges[0]
        else:
            interval = edges[3] - edges[2]
        if wall_total > interval:
            raise ValueError

        walls.append(wall_by_tag)
        threads.append(thread_by_tag)
        wall_totals.append(wall_total)
        thread_totals.append(thread_total)

    pause_residual = edges[1] - edges[0] - wall_totals[0]
    between = edges[2] - edges[1]
    still_residual = edges[3] - edges[2] - wall_totals[1]

    deltas = []
    for tag in range(1, 10):
        deltas.append(
            (
                tag,
                walls[0][tag] - walls[1][tag],
                threads[0][tag] - threads[1][tag],
            )
        )

    return (
        pause_residual,
        between,
        still_residual,
        thread_totals[0],
        thread_totals[1],
        tuple(deltas),
    )
