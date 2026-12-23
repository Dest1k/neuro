"""Compare the first and last thirds of one independently verified steady minute."""
from fractions import Fraction

if __package__:
    from ..live19.counter_bounds import counter_bounds
    from ..live19.measure_steady import RANKS, SECOND, measure_steady
    from ..live19.steady_rows import steady_rows
else:
    from counter_bounds import counter_bounds
    from measure_steady import RANKS, SECOND, measure_steady
    from steady_rows import steady_rows


def _bounds(value):
    if (type(value) not in (tuple, list) or len(value) != 2
            or any(type(item) is not int or item < 0 for item in value)
            or value[0] > value[1]):
        raise ValueError("expected nonnegative lower and upper bounds")
    return tuple(value)


def compare_bounds(first, last):
    """Compare equal-duration work bounds without treating uncertainty as noise."""
    first = _bounds(first)
    last = _bounds(last)
    first_lo, first_hi = first
    last_lo, last_hi = last
    if last_hi < first_lo:
        relation = "decline"
    elif last_lo > first_hi:
        relation = "increase"
    elif first_lo == first_hi == last_lo == last_hi:
        relation = "flat"
    else:
        relation = "indeterminate"
    if first_hi == 0:
        ratio = (None, None)
    else:
        lower = Fraction(last_lo, first_hi)
        upper = Fraction(last_hi, first_lo) if first_lo else None
        ratio = (lower, upper)
    return dict(first_tiles=first, last_tiles=last,
                delta_tiles=(last_lo - first_hi, last_hi - first_lo),
                rate_ratio_bounds=ratio, relation=relation,
                decline_possible=last_lo < first_hi)


def measure_plateau(report, progress):
    """Return per-rank and fleet comparisons, or None when no shared minute exists."""
    baseline = measure_steady(report, progress)
    if baseline is None:
        return None
    start, stop = baseline["start_ns"], baseline["end_ns"]
    if stop - start != 60 * SECOND:
        raise ValueError("expected a sixty-second baseline")
    third = (stop - start) // 3
    first_window = (start, start + third)
    last_window = (stop - third, stop)
    warm, hold = report["phases"][1:3]
    by_rank = {}
    for key in RANKS:
        rows = steady_rows(progress[key], warm["workers"][key]["first_done_ns"],
                           warm["last_ns"], hold["workers"][key]["ack_tiles"])
        first = counter_bounds(rows, *first_window, read_before_stamp=True)
        last = counter_bounds(rows, *last_window, read_before_stamp=True)
        by_rank[key] = compare_bounds(first, last)
    first_total = tuple(map(sum, zip(*(row["first_tiles"] for row in by_rank.values()))))
    last_total = tuple(map(sum, zip(*(row["last_tiles"] for row in by_rank.values()))))
    declining = tuple(key for key in RANKS if by_rank[key]["relation"] == "decline")
    return dict(start_ns=start, end_ns=stop,
                first_third_ns=first_window, last_third_ns=last_window,
                by_rank=by_rank, group=compare_bounds(first_total, last_total),
                declining_ranks=declining, all_ranks_decline=len(declining) == len(RANKS))
