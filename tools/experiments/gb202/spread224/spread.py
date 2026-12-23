# SPDX-License-Identifier: MIT
"""Compare disjoint host costs within one four-card NPROF1 sample."""
from fractions import Fraction


def _is_int(value):
    return type(value) is int


def spread(rows):
    try:
        items = list(rows)
    except TypeError:
        raise ValueError("rows must be iterable") from None

    if len(items) != 4:
        raise ValueError("exactly four card rows are required")

    checked = []
    seen_ranks = set()
    common_stages = None

    for row in items:
        if not isinstance(row, dict):
            raise ValueError("each row must be a dict")
        for key in ("rank", "completed", "span_ns", "disjoint_ns"):
            if key not in row:
                raise ValueError("row is missing " + key)

        rank = row["rank"]
        completed = row["completed"]
        span_ns = row["span_ns"]
        disjoint_ns = row["disjoint_ns"]

        if not _is_int(rank) or not 0 <= rank <= 3:
            raise ValueError("rank must be an integer from 0 through 3")
        if rank in seen_ranks:
            raise ValueError("ranks must be unique")
        seen_ranks.add(rank)

        if not _is_int(completed) or completed <= 0:
            raise ValueError("completed must be a strictly positive integer")
        if not _is_int(span_ns) or span_ns <= 0:
            raise ValueError("span_ns must be a strictly positive integer")

        if not isinstance(disjoint_ns, dict) or not disjoint_ns:
            raise ValueError("disjoint_ns must be a nonempty dict")

        stages = set()
        total = 0
        for stage, duration_ns in disjoint_ns.items():
            if not isinstance(stage, str) or not stage:
                raise ValueError("stage names must be nonempty strings")
            if not _is_int(duration_ns) or duration_ns < 0:
                raise ValueError("disjoint times must be nonnegative integers")
            stages.add(stage)
            total += duration_ns

        if total != span_ns:
            raise ValueError("disjoint times must sum exactly to span_ns")
        if common_stages is None:
            common_stages = stages
        elif stages != common_stages:
            raise ValueError("stage keys must match across all four cards")

        checked.append({
            "rank": rank,
            "completed": completed,
            "span_ns": span_ns,
            "disjoint_ns": disjoint_ns,
            "rate": Fraction(span_ns, completed),
        })

    if seen_ranks != {0, 1, 2, 3}:
        raise ValueError("ranks 0 through 3 must each occur exactly once")

    slow = checked[0]
    fast = checked[0]
    for row in checked[1:]:
        rate = row["rate"]
        if rate > slow["rate"] or (rate == slow["rate"] and row["rank"] < slow["rank"]):
            slow = row
        if rate < fast["rate"] or (rate == fast["rate"] and row["rank"] < fast["rank"]):
            fast = row

    slow_rate_us = Fraction(slow["span_ns"], slow["completed"] * 1000)
    fast_rate_us = Fraction(fast["span_ns"], fast["completed"] * 1000)
    delta_us = slow_rate_us - fast_rate_us

    by_stage_us = {}
    for stage in sorted(common_stages):
        slow_part_us = Fraction(slow["disjoint_ns"][stage], slow["completed"] * 1000)
        fast_part_us = Fraction(fast["disjoint_ns"][stage], fast["completed"] * 1000)
        by_stage_us[stage] = slow_part_us - fast_part_us

    pooled_us = Fraction(
        sum(row["span_ns"] for row in checked),
        sum(row["completed"] for row in checked) * 1000,
    )

    return {
        "slow": slow["rank"],
        "fast": fast["rank"],
        "delta_us": delta_us,
        "by_stage_us": by_stage_us,
        "pooled_us": pooled_us,
    }
