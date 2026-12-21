"""Replay a single LIVE19 cutover from ordered, same-generation observations.

Input is private numeric telemetry. The return value separates historical
uncertainty, work accepted before closure and new public outcomes.
"""


def audit_cutover(rows, cfg):
    """Raise on the first invalid transition. Never infer delivery from age."""
    keys = ("admitted", "completed", "unknown", "refused")
    fields = (*keys, "at", "active", "pending", "revision", "pid")
    last = cfg["last_seen"]
    revision = cfg["floor"]["revision"]
    unknown = last["unknown"]
    lease = None

    def advance(row, offset):
        nonlocal last
        assert type(row) is dict and row.keys() == set(fields) | {"interval", "generation"}
        assert all(type(row[k]) is int and row[k] >= 0 for k in fields)
        assert row["pid"] == cfg["PROXY"] and row["generation"] == cfg["APPGEN"]
        assert row["revision"] == revision + offset and row["at"] > last["at"]
        assert row["admitted"] == row["completed"] + row["unknown"] + row["active"]
        assert all(row[k] >= last[k] for k in keys)
        if offset == 1:
            assert row["interval"] == lease and lease[0] <= row["at"] < lease[1]
            assert row["unknown"] == last["unknown"]
        else:
            assert row["interval"] is None
        last = row

    for name in ("ready-bound", "launch-bound", "closed-bound"):
        trail = rows[name]["history"]
        assert type(trail) is list and len(trail) >= 2
        if name != "ready-bound":
            assert trail[0] == last
            trail = trail[1:]
        for row in trail:
            advance(row, 0)
    edge = last
    closed = rows["closed-bound"]["first"]
    lease = closed["interval"]
    assert type(lease) is list and len(lease) == 2 and all(type(t) is int for t in lease)
    assert edge["at"] < lease[0] and 0 < lease[1] - lease[0] <= 125_000_000_000
    assert closed["at"] - edge["at"] < 50_000_000
    advance(closed, 1)
    admitted = closed["admitted"]
    drained = rows["drained"]["row"]
    assert drained["refused"] > closed["refused"]
    for name, sent, delivered in (("drained", 0, 0), ("baseline", 0, 0),
                                   ("before-body", 1, 0), ("settled", 1, 1),
                                   ("sealed", 1, 1)):
        row = rows["success"]["sealed"] if name == "sealed" else rows[name]["row"]
        advance(row, 1)
        assert row["pending"] == 0 and row["active"] == sent - delivered
        assert row["admitted"] == admitted + sent
        assert row["completed"] == admitted - edge["unknown"] + delivered
    opened = rows["success"]["opened"]
    assert opened["at"] - last["at"] < 50_000_000
    advance(opened, 2)
    restored = rows["restored"]
    advance(restored["before"], 2)
    assert type(restored["new_demand"]) is bool
    if restored["demand_gate"] is not None:
        advance(restored["demand_gate"], 2)
        assert last["active"] and restored["new_demand"]
    advance(restored["gate"], 2)
    assert last["admitted"] >= restored["before"]["admitted"] + 2
    assert restored["new_demand"] == bool(restored["before"]["active"] or last["admitted"] > restored["before"]["admitted"] + 2)
    assert last["completed"] >= restored["before"]["completed"] + 2
    return dict(historical=edge["unknown"], since_prepare=edge["unknown"] - unknown,
                before_close=admitted - edge["admitted"], drained=admitted - edge["completed"] - edge["unknown"],
                control_delivered=1, after_open=last["unknown"] - edge["unknown"])
