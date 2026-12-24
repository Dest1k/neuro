# SPDX-License-Identifier: MIT
"""Within-block paired changes per call, with balanced order."""
from fractions import Fraction


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def paired_phase(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("rows must be a nonempty list")
    if len(rows) % 4 != 0:
        raise ValueError("rows must contain full four-record blocks")

    records = []
    common_count = None
    for record in rows:
        if not isinstance(record, tuple) or len(record) != 3:
            raise ValueError("each record must be a three-item tuple")
        variant, ns, count = record
        if not isinstance(variant, str) or variant not in ("A", "B"):
            raise ValueError("variant must be A or B")
        if not _is_int(ns) or ns <= 0:
            raise ValueError("ns must be a strictly positive integer")
        if not _is_int(count) or count <= 0:
            raise ValueError("count must be a strictly positive integer")
        if common_count is None:
            common_count = count
        elif count != common_count:
            raise ValueError("count must be identical throughout the list")
        records.append((variant, ns, count))

    block_values = []
    ab_differences = []
    ba_differences = []

    for start in range(0, len(records), 4):
        block = records[start:start + 4]
        pattern = tuple(record[0] for record in block)
        if pattern not in (("A", "B", "B", "A"), ("B", "A", "A", "B")):
            raise ValueError("each block must be ABBA or BAAB")

        differences = []
        for offset in (0, 2):
            first = block[offset]
            second = block[offset + 1]
            if first[0] == "A":
                a = first
                b = second
                order = "AB"
            else:
                a = second
                b = first
                order = "BA"

            difference = Fraction(b[1], b[2]) - Fraction(a[1], a[2])
            differences.append(difference)
            if order == "AB":
                ab_differences.append(difference)
            else:
                ba_differences.append(difference)

        block_values.append((differences[0] + differences[1]) / 2)

    median_ns = _median(block_values)
    mad_ns = _median([abs(value - median_ns) for value in block_values])

    return {
        "blocks": len(block_values),
        "median_ns": median_ns,
        "mad_ns": mad_ns,
        "ab_ns": _median(ab_differences),
        "ba_ns": _median(ba_differences),
        "faster": sum(1 for value in block_values if value < 0),
    }
