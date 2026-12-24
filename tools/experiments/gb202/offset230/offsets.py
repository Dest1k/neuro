# SPDX-License-Identifier: MIT
"""Per-card normalization of disjoint host intervals. Positive deltas mean slower."""
from fractions import Fraction


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read(records):
    if not isinstance(records, list):
        raise ValueError("input must be a list")
    if len(records) != 4:
        raise ValueError("exactly four records are required")

    by_rank = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("each record must be a dict")
        for key in ("rank", "completed", "prep", "enqueue", "sync", "batch", "span"):
            if key not in record:
                raise ValueError("record is missing " + key)

        rank = record["rank"]
        completed = record["completed"]
        prep = record["prep"]
        enqueue = record["enqueue"]
        sync = record["sync"]
        batch = record["batch"]
        span = record["span"]

        if not _is_int(rank) or not 0 <= rank <= 3:
            raise ValueError("rank must be an integer from 0 through 3")
        if rank in by_rank:
            raise ValueError("ranks must be unique")
        if not _is_int(completed) or completed <= 0:
            raise ValueError("completed must be a strictly positive integer")
        for name, value in (
            ("prep", prep),
            ("enqueue", enqueue),
            ("sync", sync),
            ("batch", batch),
            ("span", span),
        ):
            if not _is_int(value) or value < 0:
                raise ValueError(name + " must be a nonnegative integer")

        if prep + enqueue + sync > batch or batch > span:
            raise ValueError("timers must satisfy prep+enqueue+sync <= batch <= span")

        by_rank[rank] = {
            "completed": completed,
            "prep": prep,
            "enqueue": enqueue,
            "sync": sync,
            "batch": batch,
            "span": span,
        }

    if set(by_rank) != {0, 1, 2, 3}:
        raise ValueError("ranks 0 through 3 must each occur exactly once")
    return by_rank


def _us(value_ns, completed):
    return Fraction(value_ns, completed * 1000)


def offsets(a, b):
    rows_a = _read(a)
    rows_b = _read(b)

    result = {}
    for rank in range(4):
        ra = rows_a[rank]
        rb = rows_b[rank]

        host_a = _us(ra["prep"] + ra["enqueue"], ra["completed"])
        host_b = _us(rb["prep"] + rb["enqueue"], rb["completed"])
        host = host_b - host_a

        wait_a = _us(ra["sync"], ra["completed"])
        wait_b = _us(rb["sync"], rb["completed"])
        wait = wait_b - wait_a

        other_a = _us(
            ra["batch"] - ra["prep"] - ra["enqueue"] - ra["sync"],
            ra["completed"],
        )
        other_b = _us(
            rb["batch"] - rb["prep"] - rb["enqueue"] - rb["sync"],
            rb["completed"],
        )
        other = other_b - other_a

        outside_a = _us(ra["span"] - ra["batch"], ra["completed"])
        outside_b = _us(rb["span"] - rb["batch"], rb["completed"])
        outside = outside_b - outside_a

        total = _us(rb["span"], rb["completed"]) - _us(ra["span"], ra["completed"])

        if host + wait + other + outside != total:
            raise ValueError("decomposed deltas do not sum to total")

        if host < 0 and wait > 0:
            absorbed = min(-host, wait)
        else:
            absorbed = Fraction(0)

        result[rank] = {
            "host": host,
            "wait": wait,
            "other": other,
            "outside": outside,
            "total": total,
            "absorbed": absorbed,
        }

    return result
