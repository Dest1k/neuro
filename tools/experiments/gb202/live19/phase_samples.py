"""Join GPU0 samples to the client content interval without mixing clock domains."""

from statistics import median


def summarize(phase, report):
    """Use only fully contained reads, including clock conversion uncertainty.

    Return None without usable observations. First and last client content
    delimit a proxy interval, not exact engine timestamps or token-level ITL.
    """
    if not isinstance(phase, dict) or not isinstance(report, dict):
        return None
    first = report.get("content_first_ns")
    last = report.get("content_last_ns")
    base = phase.get("boot_ns")
    uncertainty = phase.get("uncertainty_ns")
    rows = phase.get("rows")
    if (any(type(x) is not int for x in (first, last, base, uncertainty))
            or not (0 < first < last and base > 0 and 0 <= uncertainty <= 1_000_000)
            or not isinstance(rows, (tuple, list)) or not 1 <= len(rows) <= 128):
        return None

    accepted = []
    previous = -1
    for row in rows:
        if (not isinstance(row, (list, tuple)) or len(row) != 6
                or any(type(v) is not int for v in row)):
            return None
        lo, hi, sm, mw, temp, util = row
        if not (previous < lo <= hi and sm > 0 and mw >= 0
                and 0 < temp < 92 and 0 <= util <= 100):
            return None
        previous = lo
        if first <= base + lo * 1000 and base + hi * 1000 + uncertainty <= last:
            accepted.append((sm, mw, temp, util))

    if not accepted:
        return None
    out = {"samples": len(accepted), "content_span_ns": last - first,
           "clock_uncertainty_ns": uncertainty}
    for key, values in zip(("sm_mhz", "power_mw", "temp_c", "util_pct"),
                           zip(*accepted), strict=True):
        out[key] = {"min": min(values), "median": median(values), "max": max(values)}
    return out
