"""Offline FRESH87 evidence model and ORDER86 arithmetic. No grant or IO."""

from re import fullmatch


FRESH_NS = 250_000_000


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _snapshot(row):
    require(type(row) is dict, "invalid snapshot")
    for key in ("revision", "observed_ns", "settled_ns", "marker_ns", "protected_ns"):
        require(type(row.get(key)) is int and row[key] >= 0, "invalid snapshot time")
    require(type(row.get("state_sha256")) is str
            and fullmatch("[0-9a-f]{64}", row["state_sha256"]) is not None,
            "invalid state identity")
    for key in ("hold_active", "demand_active", "fault"):
        require(type(row.get(key)) is bool, "invalid state flag")
    require(row["hold_active"] and not row["demand_active"] and not row["fault"],
            "revoked snapshot")
    require(max(row["settled_ns"], row["marker_ns"], row["protected_ns"])
            <= row["observed_ns"], "evidence after observation")
    return dict(row)


def permit_after_fresh26(base, read_current, now_ns):
    """Use one current recheck, never carry evidence across a changed state."""
    base = _snapshot(base)
    current = _snapshot(read_current())
    require(type(now_ns) is int and now_ns >= 0, "invalid grant time")
    require(base["revision"] == current["revision"], "state revision changed")
    require(base["state_sha256"] == current["state_sha256"], "state changed")
    require(base["observed_ns"] <= current["observed_ns"] <= now_ns,
            "old or future recheck")
    require(now_ns - current["observed_ns"] <= FRESH_NS, "stale current evidence")
    return True


def order86_facts(document):
    """Compute same-worker-clock durations without assigning unmeasured branches."""
    worker = document["series"]["B13"]["worker"]
    handoff = worker["handoff_ns"]
    for key in ("settled_to_grant", "grant_to_first", "settled_to_first"):
        require(type(handoff.get(key)) is int and handoff[key] >= 0,
                "invalid handoff")
    require(handoff["settled_to_first"]
            == handoff["settled_to_grant"] + handoff["grant_to_first"],
            "inconsistent handoff")
    fresh = worker["fresh_check_ns"]
    require(type(fresh) is int and 0 <= fresh <= handoff["settled_to_grant"],
            "invalid fresh check")
    require(worker["next_grant"] == worker["hold_last"] + 1, "reused command")
    return dict(fresh_check_ns=fresh,
                outside_fresh_ns=handoff["settled_to_grant"] - fresh,
                settled_to_first_ns=handoff["settled_to_first"],
                second_pass_branches_known=False)
