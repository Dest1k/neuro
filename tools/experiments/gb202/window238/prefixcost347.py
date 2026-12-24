# SPDX-License-Identifier: MIT
"""First scan only. Keep the reference error order without replaying the prefix."""


def parse(original, require, output, resumes):
    if type(resumes) is not dict or resumes or type(output) is not bytes:
        return original(output, resumes)
    rows = []
    previous_stamp = -1
    previous_tiles = 0
    for line in output.splitlines():
        if line[:7] == b"NPROG1 ":
            fields = line.split()
            if len(fields) == 4:
                stamp, tiles, duty = int(fields[1]), int(fields[2]), int(fields[3])
            else:
                # The reference unpacks a lazy map. A conversion can fail
                # before an arity error, including on the fourth value.
                stamp, tiles, duty = map(int, fields[1:])
            if stamp < 0 or tiles < 0 or not -2 <= duty <= 1000:
                require(False, "invalid progress")
            if stamp <= previous_stamp or tiles < previous_tiles:
                require(False, "non-monotonic progress")
            rows.append((stamp, tiles, duty))
            previous_stamp, previous_tiles = stamp, tiles
        elif line.startswith(b"NRESUME1 "):
            values = line.split()[1:]
            if len(values) == 4 and all(v.isdigit() and len(v) <= 19 for v in values):
                seq, done, admitted, _ = map(int, values)
                resumes[seq] = (admitted, done)
    return rows
