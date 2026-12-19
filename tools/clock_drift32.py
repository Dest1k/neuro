"""Offline summaries for isolated two-reply clock diagnostics. No transport."""

from fractions import Fraction
from math import ceil, floor


def summarize_pair(rows):
    """Report each failure and the original strict overlap, without filtering."""
    if len(rows) != 2:
        raise ValueError("two observation slots required")
    failed = []
    for index, row in enumerate(rows, 1):
        audit = row["audit"]
        for group, flags in (("probe", audit["checks"]), ("path", row["path_checks"])):
            failed.extend((index, group + "." + k) for k, v in flags.items() if not v)
        if row.get("error"):
            failed.append((index, row["stage"] + "/" + row["error"]))
        if not audit["valid"]:
            failed.append((index, "invalid"))
        if not audit["accepted"]:
            failed.append((index, "refused"))
    overlap = None
    if all(
        r["audit"]["lo_ns"] is not None and r["audit"]["hi_ns"] is not None
        for r in rows
    ):
        lo = max(r["audit"]["lo_ns"] for r in rows)
        hi = min(r["audit"]["hi_ns"] for r in rows)
        overlap = hi - lo
        if overlap <= 0:
            failed.append((0, "overlap"))
    else:
        failed.append((0, "missing_interval"))
    return {"passed": not failed, "failed": failed, "overlap_ns": overlap}


def _measured(row):
    # A sign, magnitude or nesting refusal can still be a valid time observation.
    a = row["audit"]
    return (
        a["valid"]
        and not row.get("error")
        and all(row["path_checks"].values())
        and a["lo_ns"] is not None
        and a["hi_ns"] is not None
    )


def drift(earlier, later):
    """Envelope over all valid cross-pairs. Call only on a common monotonic axis.

    Delta is later source-minus-guest minus earlier source-minus-guest.
    Return ppm times 1000, rounded outwards. A gap does not imply a linear drift.
    """
    if len(earlier) != 2 or len(later) != 2:
        raise ValueError("two complete phase records required")
    changes, ratios, spans = [], [], []
    for left in earlier:
        for right in later:
            if not (_measured(left) and _measured(right)):
                continue
            a, b = left["audit"], right["audit"]
            gap = right["start_mono_ns"] - left["start_mono_ns"]
            dt = (gap - a["age_ns"], gap + b["age_ns"])
            if (
                dt[0] <= 0
                or a["age_ns"] < 0
                or b["age_ns"] < 0
                or a["lo_ns"] > a["hi_ns"]
                or b["lo_ns"] > b["hi_ns"]
            ):
                raise ValueError("inconsistent time bounds")
            delta = (b["lo_ns"] - a["hi_ns"], b["hi_ns"] - a["lo_ns"])
            changes.extend(delta)
            spans.extend(dt)
            ratios.extend(Fraction(d * 10**9, t) for d in delta for t in dt)
    if not changes:
        return {"comparisons": 0, "span_ns": None, "delta_ns": None, "ppb": None}
    return {
        "comparisons": len(changes) // 2,
        "span_ns": [min(spans), max(spans)],
        "delta_ns": [min(changes), max(changes)],
        "ppb": [floor(min(ratios)), ceil(max(ratios))],
    }
