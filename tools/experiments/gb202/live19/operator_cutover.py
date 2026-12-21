"""Replay a single LIVE19 cutover from ordered, same-generation observations.

Input is private numeric telemetry. The return value separates historical
uncertainty, work accepted before closure and new public outcomes.
"""


def open_progress(left, right):
    """Check two open gate() projections, after checking their source bindings."""
    cumulative = ("admitted", "completed", "unknown", "refused")
    fields = (*cumulative, "active", "pending", "at", "revision")
    for row in (left, right):
        if (type(row) is not dict or row.keys() != set(fields) | {"open", "read_ns"}
                or row["open"] is not True
                or any(type(row[k]) is not int or row[k] < 0 for k in fields)
                or type(row["read_ns"]) is not int or not 0 < row["read_ns"] < 10**9
                or row["at"] == 0
                or row["admitted"] != row["completed"] + row["active"] + row["unknown"]):
            raise ValueError("invalid open observation")
    if (right["at"] <= left["at"] or right["revision"] != left["revision"]
            or any(right[k] < left[k] for k in cumulative)):
        raise ValueError("discontinuous public history")
    return True


def service_accounting(previous, data, *, prior_gateway, gateway):
    """Replay two service samples and final. No direct-path or delivery verdict.

    gate() drops identity. Supply (pid, generation) from the respective
    pinned readers after independently verifying boot and process continuity.
    """
    if (type(gateway) is not tuple or len(gateway) != 2 or gateway != prior_gateway
            or type(gateway[0]) is not int or gateway[0] <= 1
            or type(gateway[1]) is not str or len(gateway[1]) != 32
            or any(c not in "0123456789abcdef" for c in gateway[1])):
        raise ValueError("different gateway")
    try:
        rows = [previous, data["first"]["left"], data["first"]["right"],
                data["second"]["left"], data["second"]["right"], data["final"]]
        for left, right in zip(rows, rows[1:]):
            open_progress(left, right)
        if (type(data["begin"]) is not int or type(data["end"]) is not int
                or not previous["at"] < data["begin"] <= rows[1]["at"]
                or rows[-1]["at"] > data["end"]):
            raise ValueError("invalid observation bounds")
    except (KeyError, TypeError) as error:
        raise ValueError("incomplete service record") from error

    def change(left, right):
        return {key: right[key] - left[key] for key in
                ("admitted", "completed", "active", "pending", "unknown", "refused")}

    return dict(to_first=change(previous, rows[1]), within=change(rows[1], rows[-1]),
                last_seen=dict(rows[-1], pid=gateway[0], generation=gateway[1], interval=None))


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
