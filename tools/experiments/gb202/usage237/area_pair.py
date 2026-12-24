from fractions import Fraction


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read(rows):
    if not isinstance(rows, list) or len(rows) != 2:
        raise ValueError("each argument must be a list of exactly two clients")

    clients = []
    for entry in rows:
        if not isinstance(entry, tuple) or len(entry) != 4:
            raise ValueError("each client must be an (n, before, during, after) tuple")
        n, before, during, after = entry
        if not _is_int(n) or n <= 0:
            raise ValueError("n must be a strictly positive integer")
        if not _is_int(before) or before < 0:
            raise ValueError("before must be a nonnegative integer")
        if not _is_int(during) or during < 0:
            raise ValueError("during must be a nonnegative integer")
        if not _is_int(after) or after < 0:
            raise ValueError("after must be a nonnegative integer")
        clients.append((n, before, during, after))
    return clients


def paired(a, b):
    rows_a = _read(a)
    rows_b = _read(b)

    phases = []
    totals = []

    for client in range(2):
        na, a_before, a_during, a_after = rows_a[client]
        nb, b_before, b_during, b_after = rows_b[client]
        if na != nb:
            raise ValueError("n must match for the same client between experiments")

        before = Fraction(b_before - a_before, na)
        during = Fraction(b_during - a_during, na)
        after = Fraction(b_after - a_after, na)

        phases.append((before, during, after))
        totals.append(before + during + after)

    phases_tuple = (phases[0], phases[1])
    totals_tuple = (totals[0], totals[1])

    if totals_tuple[0] >= totals_tuple[1]:
        worst = totals_tuple[0]
        client = 0
    else:
        worst = totals_tuple[1]
        client = 1

    return {
        "phases": phases_tuple,
        "totals": totals_tuple,
        "worst": worst,
        "client": client,
    }
