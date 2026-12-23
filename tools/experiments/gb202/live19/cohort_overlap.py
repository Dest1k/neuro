"""Summarize one cohort of verified client intervals in BOOTTIME."""


def overlap_ns(rows):
    """Measure half-open intervals [body_ns, eof_ns) without scanning time.

    ``rows`` must be a list of 1..8 exact ``(rid, body_ns, eof_ns)`` tuples.
    Labels are unique non-empty strings and times are exact positive ints
    (not bools) with ``body_ns < eof_ns``. The input is not modified.

    Examples:
    >>> overlap_ns([("a", 1, 5), ("b", 5, 9)])
    {'span_ns': 8, 'busy_ns': 8, 'overlap_ns': 0, 'peak': 1}
    >>> overlap_ns([("a", 1, 9), ("b", 3, 5)])
    {'span_ns': 8, 'busy_ns': 8, 'overlap_ns': 2, 'peak': 2}
    """
    if type(rows) is not list or not 1 <= len(rows) <= 8:
        raise ValueError("rows must be a list of 1..8 tuples")

    intervals = []
    labels = set()
    for row in rows:
        if type(row) is not tuple or len(row) != 3:
            raise ValueError("each row must be an exact (rid, body_ns, eof_ns) tuple")
        rid, body_ns, eof_ns = row
        if type(rid) is not str or not rid:
            raise ValueError("rid must be a non-empty string")
        if rid in labels:
            raise ValueError("rid must be unique")
        labels.add(rid)
        if (type(body_ns) is not int or type(eof_ns) is not int
                or not 0 < body_ns < eof_ns):
            raise ValueError("times must be exact ints with 0 < body_ns < eof_ns")
        intervals.append((body_ns, eof_ns))

    events = []
    for body_ns, eof_ns in intervals:
        events.append((body_ns, 1))
        events.append((eof_ns, -1))
    # At an equal timestamp an end precedes a start: [a, t) and [t, b) touch.
    events.sort()

    active = 0
    previous = events[0][0]
    busy_ns = 0
    overlap_ns_value = 0
    peak = 0
    for timestamp, delta in events:
        elapsed = timestamp - previous
        if active:
            busy_ns += elapsed
        if active >= 2:
            overlap_ns_value += elapsed
        active += delta
        if active > peak:
            peak = active
        previous = timestamp

    return {
        "span_ns": max(eof for _, eof in intervals) - min(body for body, _ in intervals),
        "busy_ns": busy_ns,
        "overlap_ns": overlap_ns_value,
        "peak": peak,
    }


def cohort_overlap(plan, reports):
    """For one verified window, measure client overlap, not GPU concurrency."""
    from control_witness import CohortPlan, delivered

    entries = CohortPlan(plan).entries
    if type(reports) not in (list, tuple) or len(reports) != len(entries):
        raise ValueError("incomplete cohort")
    rows = []
    for report in reports:
        if type(report) is not dict or type(report.get("rid")) is not str:
            raise ValueError("missing request identity")
        rid = report["rid"]
        if rid not in entries:
            raise ValueError("unexpected client")
        delivered(report, entries[rid])
        rows.append((rid, report["body_ns"], report["eof_ns"]))
    return overlap_ns(rows)
