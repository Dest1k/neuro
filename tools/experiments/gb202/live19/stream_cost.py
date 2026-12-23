"""Summarize verified inter-fragment gaps without changing the input."""


def stream_cost(gaps_ns):
    """Return aggregate costs for a list of at least three positive ints.

    ``median_ns`` is the usual median: the middle value for odd length and
    the arithmetic mean of the two middle values for even length.
    ``rest_ns`` removes exactly one maximum value. ``early_ns`` sums the
    first ``count // 2`` entries in input order; ``late_ns`` is the rest.
    """
    if type(gaps_ns) is not list or len(gaps_ns) < 3:
        raise ValueError("gaps_ns must be a list of at least three exact positive ints")
    if any(type(gap) is not int or gap <= 0 for gap in gaps_ns):
        raise ValueError("gaps_ns entries must be positive exact ints")

    count = len(gaps_ns)
    ordered = sorted(gaps_ns)
    middle = count // 2
    if count % 2:
        median_ns = ordered[middle]
    else:
        median_ns = (ordered[middle - 1] + ordered[middle]) / 2
    total_ns = sum(gaps_ns)
    max_ns = max(gaps_ns)
    early_ns = sum(gaps_ns[:middle])

    return {
        "count": count,
        "total_ns": total_ns,
        "median_ns": median_ns,
        "max_ns": max_ns,
        "rest_ns": total_ns - max_ns,
        "early_ns": early_ns,
        "late_ns": total_ns - early_ns,
    }
