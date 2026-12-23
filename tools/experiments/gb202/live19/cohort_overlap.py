"""Summarize verified client intervals or compare two cohorts in BOOTTIME."""

from hashlib import sha256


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


def client_pair(plan_a, reports_a, plan_b, reports_b, *, prepared, bind_body):
    """Return both cohort summaries and B-minus-A duration deltas.

    Both sides are first validated by ``cohort_overlap``. Plans must have
    equal length and matching prepared inputs, ``prompt_tokens`` and
    ``completion_tokens`` at each position. Request identities must be
    distinct across sides. Reports are looked up by RID within their own
    side, so delivery order is irrelevant. Raw timestamps from different
    windows are never subtracted.

    Pass the shared prepared bytes per plan position and the client's
    pure bind_body. The wire digest includes the per-window request ID.
    Cache state and profile matching remain the caller's responsibility.
    """
    summary_a = cohort_overlap(plan_a, reports_a)
    summary_b = cohort_overlap(plan_b, reports_b)
    if (type(prepared) not in (list, tuple) or len(prepared) != len(plan_a)
            or len(plan_a) != len(plan_b)):
        raise ValueError("cohort plans differ in length")

    reports_by_a = {report["rid"]: report for report in reports_a}
    reports_by_b = {report["rid"]: report for report in reports_b}
    if reports_by_a.keys() & reports_by_b.keys():
        raise ValueError("request identities must differ across cohorts")

    rows = []
    for payload, entry_a, entry_b in zip(prepared, plan_a, plan_b):
        for entry in (entry_a, entry_b):
            wire = bind_body(payload, entry["rid"])
            if sha256(wire).hexdigest() != entry["body_sha256"]:
                raise ValueError("body mismatch at cohort position")
        if entry_a["prompt_tokens"] != entry_b["prompt_tokens"]:
            raise ValueError("prompt size mismatch at cohort position")
        if entry_a["completion_tokens"] != entry_b["completion_tokens"]:
            raise ValueError("completion size mismatch at cohort position")

        report_a = reports_by_a[entry_a["rid"]]
        report_b = reports_by_b[entry_b["rid"]]
        first_a = report_a["content_first_ns"] - report_a["body_ns"]
        first_b = report_b["content_first_ns"] - report_b["body_ns"]
        finish_a = report_a["finish_ns"] - report_a["body_ns"]
        finish_b = report_b["finish_ns"] - report_b["body_ns"]
        rows.append({
            "first_ns": first_b - first_a,
            "finish_ns": finish_b - finish_a,
        })

    return {"a": summary_a, "b": summary_b, "deltas": rows}
