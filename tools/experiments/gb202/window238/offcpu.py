def offcpu(rows):
    if type(rows) is not tuple or len(rows) < 2 or len(rows) > 32:
        raise ValueError

    limit = (1 << 63) - 1
    count = len(rows)
    lower = [0] * count
    upper = [0] * count

    previous_after = None
    previous_cpu = None

    for index, row in enumerate(rows):
        if type(row) is not tuple or len(row) != 3:
            raise ValueError
        before, cpu, after = row
        for value in (before, cpu, after):
            if type(value) is not int or value < 0 or value > limit:
                raise ValueError

        if before > after:
            raise ValueError
        if previous_after is not None and before < previous_after:
            raise ValueError
        if previous_cpu is not None and cpu < previous_cpu:
            raise ValueError

        lower[index] = before - cpu
        upper[index] = after - cpu
        previous_after = after
        previous_cpu = cpu

    prefix_min = [0] * count
    running = lower[0]
    if running > upper[0]:
        raise ValueError
    prefix_min[0] = running

    for index in range(1, count):
        if running < lower[index]:
            running = lower[index]
        if running > upper[index]:
            raise ValueError
        prefix_min[index] = running

    suffix_max = [0] * count
    running = upper[count - 1]
    if running < lower[count - 1]:
        raise ValueError
    suffix_max[count - 1] = running

    for index in range(count - 2, -1, -1):
        if running > upper[index]:
            running = upper[index]
        if running < lower[index]:
            raise ValueError
        suffix_max[index] = running

    result = []
    for index in range(count - 1):
        minimum = lower[index + 1] - upper[index]
        if minimum < 0:
            minimum = 0
        maximum = suffix_max[index + 1] - prefix_min[index]
        result.append((minimum, maximum))

    return tuple(result)
