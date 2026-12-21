"""Isolated ADMISSION69 decision delta. No I/O and no production integration."""
from control_witness import ControlWitness
from gateway_witness3 import check, require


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


def open_reasons(row, begin, end, floor, last_seen):
    reasons = stage_reasons(row, begin, end, floor, last_seen)
    high_water = max(floor["unknown"], last_seen["unknown"])
    if row["unknown"] < high_water and "unknown_reset" not in reasons:
        reasons.append("unknown_reset")
    return [reason for reason in reasons if reason not in ("pending", "unknown_growth")]


def final_binding(row, begin, end, pid, generation, lease, reconciled):
    check(row, pid, generation, begin, end)
    require(type(reconciled) is tuple and len(reconciled) == 4)
    require(type(reconciled[1]) is str and all(type(reconciled[i]) is int for i in (0, 2, 3)))
    require(reconciled == (pid, generation, row["at"], row["unknown"]))
    require(row["interval"] == list(lease) and row["active"] == row["pending"] == 0)
    return ControlWitness(pid, generation, lease, row, begin, end)
