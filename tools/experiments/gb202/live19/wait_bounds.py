"""Offline WAIT12 estimates. No driver, gateway or admission decisions."""

from retiring_overlap import overlap
from scheduler_wait import attribute


def _span(wall, wait, extra, width):
    """Bounds if counter increments fall within their measurement bracket."""
    if wait is None or wait > wall + extra:
        return None
    return max(0, wait - extra - (wall - width)), min(wait, width)


def outstanding(first, late):
    """Compare only outstanding calls with a recorded end in the same poll.

    Counters span more than each call. Their increments cannot be located
    precisely, including with respect to the first fault. Never sum slots.
    """
    shared = overlap(first["intervals"], late["intervals"])
    slots = shared["pending_slots"]
    common = shared["common_ns"]
    early = attribute(first)
    result = []
    for before, row in zip(early, attribute(late), strict=True):
        if before["cpu_ns"] is not None and before != row:
            raise ValueError("changed scheduler sample")
        if row["slot"] not in slots:
            continue
        wall, wait, extra = row["wall_ns"], row["wait_ns"], row["bracket_extra_ns"]
        inside = _span(wall, wait, extra, wall)
        result.append(dict(
            slot=row["slot"], wall_ns=wall, wait_ns=inside,
            wait_in_overlap_ns=_span(wall, wait, extra, common),
            min_after_wait_ns=None if inside is None else wall - inside[1],
        ))
    return result


def initial_budget(first, late):
    """Remaining freshness at poll start, conditional on a common last sample.

    The first age is read before the running cycle snapshot. The late age
    is read after the cycle ends. Do not equate either bound with an exact
    inter-sample pause. Negative values mean freshness already expired.
    """
    overlap(first["intervals"], late["intervals"])
    for row in (first, late):
        for key in ("age_ns", "cycle_ns", "limit_ns", "samples", "finished"):
            if type(row[key]) is not int or row[key] < 0:
                raise ValueError("invalid clock or counter")
    if (first["finished"] != 0 or late["finished"] != 1
            or first["cycle_ns"] > late["cycle_ns"]
            or first["samples"] == 0 or first["limit_ns"] == 0
            or any(first[k] != late[k] for k in ("samples", "limit_ns", "phase", "action"))):
        raise ValueError("incompatible poll snapshots")
    lower = max(0, first["age_ns"] - first["cycle_ns"])
    upper = late["age_ns"] - late["cycle_ns"]
    if lower > upper:
        raise ValueError("inconsistent time bounds")
    return first["limit_ns"] - upper, first["limit_ns"] - lower
