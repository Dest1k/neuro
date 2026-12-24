# SPDX-License-Identifier: MIT
"""First progress299 snapshot only. The full audit also needs resume records."""


def first(raw, edge, require):
    if type(raw) is not bytes:
        raise ValueError
    if type(edge) is not int or edge < 0:
        raise ValueError

    last_stamp = None
    last_tiles = None
    count = 0

    for line in raw.splitlines():
        if not line.startswith(b"NPROG1 "):
            continue
        stamp, tiles, duty = map(int, line.split()[1:])
        require(
            stamp >= 0 and tiles >= 0 and -2 <= duty <= 1000,
            "invalid progress",
        )
        require(
            last_stamp is None or (stamp > last_stamp and tiles >= last_tiles),
            "non-monotonic progress",
        )
        if stamp >= edge:
            count += 1
        last_stamp = stamp
        last_tiles = tiles

    return raw, edge, last_stamp, last_tiles, count
