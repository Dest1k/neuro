"""Report every admission mismatch from one authenticated gateway sample.

The caller verifies the snapshot schema, counter balance, PID, generation
and clock interval with read3. The immutable floor and latest observation
are bound before deployment. An active public request may still drain.
"""


def stage_reasons(row, begin, end, floor, last_seen):
    reasons = []
    if row["interval"] is not None:
        reasons.append("closed")
    if row["revision"] != floor["revision"]:
        reasons.append("revision")
    if row["unknown"] > floor["unknown"]:
        reasons.append("unknown_growth")
    if row["unknown"] < floor["unknown"]:
        reasons.append("unknown_reset")
    if row["pending"]:
        reasons.append("pending")
    for field in ("admitted", "completed", "refused"):
        if row[field] < last_seen[field]:
            reasons.append(field + "_regression")
    if begin <= last_seen["at"]:
        reasons.append("stale")
    if end - begin >= 50_000_000:
        reasons.append("slow")
    return reasons
