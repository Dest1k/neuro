"""Report every admission mismatch from one authenticated gateway sample.

The caller verifies the snapshot schema, counter balance, PID, generation
and clock interval with read3. The latest observation must extend the
historical floor. Retain each successful read3 triple as the next lower
bound, including the last one before constructing Phases(prepared=...).
Neither public work nor a terminal outcome proves idle.
"""


def stage_reasons(row, begin, end, floor, last_seen):
    reasons = []
    if row["interval"] is not None or last_seen.get("interval") is not None:
        reasons.append("closed")
    if not row["revision"] == last_seen["revision"] == floor["revision"]:
        reasons.append("revision")
    if row["unknown"] < last_seen["unknown"] or last_seen["unknown"] < floor["unknown"]:
        reasons.append("unknown_reset")
    for field in ("admitted", "completed", "refused"):
        if not floor[field] <= last_seen[field] <= row[field]:
            reasons.append(field + "_regression")
    if not floor["at"] <= last_seen["at"] < begin:
        reasons.append("stale")
    if end - begin >= 50_000_000:
        reasons.append("slow")
    return reasons
