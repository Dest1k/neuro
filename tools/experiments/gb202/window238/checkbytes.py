def checkbytes(rows):
    if type(rows) is not list or len(rows) != 8:
        raise ValueError

    totals = [
        [0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0],
    ]

    for index, row in enumerate(rows):
        if type(row) is not list or len(row) != 7:
            raise ValueError
        for value in row:
            if type(value) is not int:
                raise ValueError

        epoch, rank, p, s, pending, new, covered = row
        if epoch != (1 if index < 4 else 2):
            raise ValueError
        if rank != index % 4:
            raise ValueError
        if p < 1 or p > 16777216 or s < 1 or s > 16777216 or p > s:
            raise ValueError
        if pending < 0 or new < 0 or covered < 0:
            raise ValueError
        if pending > p or covered > pending + new:
            raise ValueError
        if 13 * new > s - p or s - p > 49 * new:
            raise ValueError
        if index >= 4 and p < rows[index - 4][3]:
            raise ValueError

        target = totals[epoch - 1]
        target[0] += p
        target[1] += s
        target[2] += 2 * p
        target[3] += s - p
        target[4] += pending
        target[5] += new
        target[6] += covered

    return tuple(totals[0]), tuple(totals[1])
