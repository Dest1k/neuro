"""Check an already decoded GPU0 zero-duty telemetry suffix."""


def check_suffix(commands, snapshots, first, last, tiles):
    """Validate the closed sequence interval [first, last].

    Every sequence in the interval must occur in both exact ``dict`` inputs.
    Its command must be ``(start_ns, end_ns, duty)`` with exact integers,
    ``duty == 0`` and ``0 < start_ns <= end_ns``; its snapshot must be an
    exact integer equal to the positive integer ``tiles``. Commands are
    ordered by sequence and must not start before their predecessor's end.
    Records outside the interval are not constrained, apart from integer keys.

    Examples:
    >>> check_suffix({1: (10, 20, 0), 2: (20, 30, 0)}, {1: 64, 2: 64}, 1, 2, 64)
    True
    >>> check_suffix({1: (10, 20, 1), 2: (20, 30, 0)}, {1: 64, 2: 64}, 1, 2, 64)
    Traceback (most recent call last):
        ...
    ValueError: duty must be 0
    >>> check_suffix({1: (10, 20, 0), 3: (20, 30, 0)}, {1: 64, 3: 64}, 1, 3, 64)
    Traceback (most recent call last):
        ...
    ValueError: missing sequence in interval
    """
    if type(commands) is not dict or type(snapshots) is not dict:
        raise ValueError("commands and snapshots must be dicts")
    if type(first) is not int or type(last) is not int or not 0 < first < last:
        raise ValueError("invalid interval")
    if type(tiles) is not int or tiles <= 0:
        raise ValueError("tiles must be a positive exact int")

    for mapping in (commands, snapshots):
        for seq in mapping:
            if type(seq) is not int:
                raise ValueError("sequence keys must be exact ints")

    # Compare actual keys instead of walking a possibly enormous sparse span.
    command_seqs = sorted(seq for seq in commands if first <= seq <= last)
    snapshot_seqs = sorted(seq for seq in snapshots if first <= seq <= last)
    if command_seqs != snapshot_seqs or len(command_seqs) != last - first + 1:
        raise ValueError("missing sequence in interval")

    previous_end = None
    if first - 1 in commands:
        predecessor = commands[first - 1]
        if (type(predecessor) is not tuple or len(predecessor) != 3
                or type(predecessor[1]) is not int):
            raise ValueError("invalid predecessor command")
        previous_end = predecessor[1]

    for seq in command_seqs:
        command = commands[seq]
        if type(command) is not tuple or len(command) != 3:
            raise ValueError("invalid command record")
        start_ns, end_ns, duty = command
        if (type(start_ns) is not int or type(end_ns) is not int
                or type(duty) is not int):
            raise ValueError("command fields must be exact ints")
        if duty != 0:
            raise ValueError("duty must be 0")
        if not 0 < start_ns <= end_ns:
            raise ValueError("invalid command time interval")
        if previous_end is not None and start_ns < previous_end:
            raise ValueError("command starts before predecessor ends")

        count = snapshots[seq]
        if type(count) is not int or count != tiles:
            raise ValueError("tiles must remain equal and exact")

        previous_end = end_ns

    return True
