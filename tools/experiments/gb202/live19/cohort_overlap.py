"""Summarize verified client intervals or compare two cohorts in BOOTTIME."""

from hashlib import sha256
from re import fullmatch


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
    For a comparison with per-request cache evidence use cache_matched_pair.
    Profile and concurrency matching remain the caller's responsibility.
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


def cache_vector(plan, reports, hits=None):
    """Resolve cached tokens in plan order, or return None for ambiguous data.

    Only supply hits for a trusted counter delta covering exactly this group.
    Missing usage is unknown. A reported zero is an observation.
    """
    if type(plan) not in (list, tuple) or not 1 <= len(plan) <= 8:
        raise ValueError("invalid cohort size")
    if type(reports) not in (list, tuple) or len(reports) != len(plan):
        raise ValueError("each planned rid needs exactly one report")
    if hits is not None and (type(hits) is not int or hits < 0):
        raise ValueError("invalid cache total")

    planned = {}
    for entry in plan:
        if type(entry) is not dict:
            raise ValueError("invalid plan entry")
        rid, limit = entry.get("rid"), entry.get("prompt_tokens")
        if type(rid) is not str or not rid or rid in planned:
            raise ValueError("invalid or duplicate planned rid")
        if type(limit) is not int or limit <= 0:
            raise ValueError("invalid prompt_tokens")
        planned[rid] = limit

    observed = {}
    for report in reports:
        if type(report) is not dict:
            raise ValueError("invalid report")
        rid = report.get("rid")
        if type(rid) is not str or rid not in planned or rid in observed:
            raise ValueError("missing, foreign or duplicate report rid")
        value = report.get("cached_tokens")
        if "cached_tokens" in report and (type(value) is not int or not 0 <= value <= planned[rid]):
            raise ValueError("invalid cached_tokens")
        observed[rid] = value

    missing = [rid for rid in planned if observed[rid] is None]
    if hits is None:
        return None if missing else tuple(observed[rid] for rid in planned)

    remaining = hits - sum(value for value in observed.values() if value is not None)
    capacity = sum(planned[rid] for rid in missing)
    if not 0 <= remaining <= capacity:
        raise ValueError("incompatible cache total")
    for rid in missing:
        # All other unknown requests can absorb at most capacity - planned[rid].
        low = max(0, remaining - (capacity - planned[rid]))
        high = min(planned[rid], remaining)
        if low != high:
            return None
        observed[rid] = low
    return tuple(observed[rid] for rid in planned)


def matched_profile(a, b):
    """Match planned workload and initial conditions, keeping peaks as observations."""
    def read(profile):
        if type(profile) is not dict:
            raise ValueError("invalid cohort profile")
        for key in ("model_sha256", "checks_sha256"):
            digest = profile.get(key)
            if type(digest) is not str or not fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("invalid profile digest")
        mode = profile.get("mode")
        offsets = profile.get("offsets_ns")
        if type(mode) is not str or mode not in ("single", "serial", "parallel"):
            raise ValueError("invalid mode")
        if (type(offsets) not in (list, tuple) or not 1 <= len(offsets) <= 8
                or (mode == "single") != (len(offsets) == 1)
                or any(type(t) is not int for t in offsets) or offsets[0] != 0
                or any(t > u for t, u in zip(offsets, offsets[1:]))):
            raise ValueError("invalid planned offsets")
        for key in ("running", "waiting"):
            if type(profile.get(key)) is not int or profile[key] < 0:
                raise ValueError("invalid initial occupancy")
        peak = profile.get("peak")
        if (type(peak) is not int or not 1 <= peak <= len(offsets)
                or (mode == "parallel") != (peak > 1)):
            raise ValueError("client overlap inconsistent with mode")
        return (mode, tuple(offsets), profile["model_sha256"], profile["checks_sha256"],
                profile["running"], profile["waiting"])

    left = read(a)
    if left != read(b):
        raise ValueError("profiles differ")
    return dict(mode=left[0], size=len(left[1]), peak_a=a["peak"], peak_b=b["peak"])


def cache_matched_pair(plan_a, reports_a, plan_b, reports_b, *, prepared, bind_body,
                       hits_a=None, hits_b=None, profile_a=None, profile_b=None):
    """Compare cache vectors and, if requested, both profiles against client evidence."""
    pair = client_pair(plan_a, reports_a, plan_b, reports_b,
                       prepared=prepared, bind_body=bind_body)
    a = cache_vector(plan_a, reports_a, hits_a)
    b = cache_vector(plan_b, reports_b, hits_b)
    if a is None or b is None:
        raise ValueError("ambiguous cache distribution")
    if a != b:
        raise ValueError("cache mismatch at cohort position")
    if profile_a is not None or profile_b is not None:
        profile = matched_profile(profile_a, profile_b)
        if (profile["size"] != len(plan_a) or profile["peak_a"] != pair["a"]["peak"]
                or profile["peak_b"] != pair["b"]["peak"]):
            raise ValueError("profile does not describe the measured clients")
        pair["profile"] = profile
    return {**pair, "cached_tokens": a}
