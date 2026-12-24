def _labels(value, length):
    if type(value) is not tuple or len(value) != length:
        raise ValueError
    previous = None
    for label in value:
        if type(label) is not int or label < 0 or label > (1 << 63) - 1:
            raise ValueError
        if previous is not None and label < previous:
            raise ValueError
        previous = label


def split(pause, still):
    _labels(pause, 10)
    _labels(still, 8)
    if still[0] < pause[-1]:
        raise ValueError

    pause_diffs = tuple(pause[index + 1] - pause[index] for index in range(9))
    still_diffs = tuple(still[index + 1] - still[index] for index in range(7))

    between = still[0] - pause[-1]
    lock = pause_diffs[0] + pause_diffs[2] + still_diffs[0] + still_diffs[2]
    audit = pause_diffs[7] + still_diffs[4]
    ready = pause_diffs[4] + still_diffs[5]
    group = still_diffs[6]
    elapsed = still[-1] - pause[0]
    other = elapsed - between - lock - audit - ready - group

    return {
        "pause": pause_diffs,
        "still": still_diffs,
        "between": between,
        "lock": lock,
        "audit": audit,
        "ready": ready,
        "group": group,
        "elapsed": elapsed,
        "other": other,
    }
