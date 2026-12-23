# SPDX-License-Identifier: MIT
"""Summarize paired SYNC221 timings. Only data from the local test belong here."""
import csv
import json
from statistics import median
import sys


def paired(rows):
    runs = list(rows)
    if len(runs) != 16:
        raise ValueError("expected eight pairs")
    pairs = []
    for i, row in enumerate(runs):
        idx, mode, *values = row
        if int(idx) != i // 2 or mode != "ABBA"[i % 4]:
            raise ValueError("pair index or alternating order mismatch")
        total, nf, file_ns, nd, dir_ns = map(int, values)
        if nf != 32 or nd != 32 or min(file_ns, dir_ns) <= 0 or total < file_ns + dir_ns:
            raise ValueError("unexpected checkpoint count or timing")
        if i % 2 == 0:
            pairs.append({})
        pairs[-1][mode] = dict(total=total, file=file_ns, directory=dir_ns)
    out = {}
    for key in ("total", "file", "directory"):
        a, b = ([p[m][key] / (32 * 64 * 1000) for p in pairs] for m in "AB")
        differences = [y - x for x, y in zip(a, b)]
        out[key] = dict(fsync_us=median(a), fdatasync_us=median(b),
                        median_delta_us=median(differences),
                        delta_ab_us=median(differences[::2]), delta_ba_us=median(differences[1::2]),
                        faster_pairs=sum(d < 0 for d in differences))
    return out


if __name__ == "__main__":
    print(json.dumps(paired(csv.reader(sys.stdin)), indent=2))
