# SPDX-License-Identifier: MIT
"""Offline candidate for the *first* complete _progress scan on dense logs."""


def parse(original, output, resumes):
    # The measured audit gives _progress a new, empty dictionary per rank.
    # Preserve the original for other callers, including observable mappings.
    if type(resumes) is not dict or resumes or type(output) is not bytes:
        return original(output, resumes)
    pending = {}
    rows = []
    previous_stamp = -1
    previous_tiles = 0
    try:
        for line in output.splitlines():
            if line[:7] == b"NPROG1 ":
                _, stamp, tiles, duty = line.split()
                stamp, tiles, duty = int(stamp), int(tiles), int(duty)
                if stamp <= previous_stamp or tiles < previous_tiles or not -2 <= duty <= 1000:
                    break
                rows.append((stamp, tiles, duty))
                previous_stamp, previous_tiles = stamp, tiles
            elif line.startswith(b"NRESUME1 "):
                values = line.split()[1:]
                if len(values) == 4 and all(v.isdigit() and len(v) <= 19 for v in values):
                    seq, done, admitted, _ = map(int, values)
                    pending[seq] = (admitted, done)
        else:
            resumes.update(pending)
            return rows
    except ValueError:
        pass
    # Throw away tentative changes. On malformed input only the reference
    # parser may commit partial effects before raising its original exception.
    del rows, pending
    return original(output, resumes)
