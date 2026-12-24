"""Replay a single LIVE19 cutover from ordered, same-generation observations.

Input is private numeric telemetry. The return value separates historical
uncertainty, work accepted before closure and new public outcomes.
"""
from window_budget import ARCHIVE, ArmedWindow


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


def audit_cutover(rows, cfg, *, window=ARCHIVE):
    """Raise on the first invalid transition. Never infer delivery from age."""
    if not __debug__:
        raise RuntimeError("cutover replay requires assertions")
    changes = rows.get("extensions", [])
    chain = []
    current = window
    if window is ARCHIVE:
        assert not changes and "operation" not in cfg and "generation" not in cfg
    else:
        assert type(window) is ArmedWindow
        assert window.operation == cfg["operation"]
        assert type(cfg["generation"]) is type(window.generation)
        assert window.generation == cfg["generation"]
        while current.previous is not None:
            chain.append(current)
            current = current.previous
        assert type(changes) is list and len(changes) == len(chain)
    remaining = list(zip(changes, reversed(chain)))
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
            if current is not ARCHIVE:
                assert row["at"] < current.timer_due_ns
        else:
            assert row["interval"] is None
        last = row

    # The last open edge is mandatory. Earlier samples can corroborate
    # monotonicity without making separate ready and launch archives mandatory.
    history = rows["closed-bound"]["history"]
    assert isinstance(history, list) and history
    for name in ("ready-bound", "launch-bound", "closed-bound"):
        for row in rows.get(name, {}).get("history", ()):
            if row != last:
                advance(row, 0)
    assert last["at"] > cfg["last_seen"]["at"]
    edge = last
    closed = rows["closed-bound"]["first"]
    lease = closed["interval"]
    assert type(lease) is list and len(lease) == 2 and all(type(t) is int for t in lease)
    assert edge["at"] < lease[0] < lease[1]
    if current is ARCHIVE:
        assert lease[1] - lease[0] <= ARCHIVE.max_lease_ns
    else:
        assert tuple(lease) == current.plan.lease
        assert closed["at"] < current.plan.start_ns + current.plan.drain_ns
    assert closed["at"] - edge["at"] < 50_000_000
    advance(closed, 1)
    admitted = closed["admitted"]
    drained = rows["drained"]["row"]
    assert drained["refused"] > closed["refused"]
    for name, sent, delivered in (("drained", 0, 0), ("baseline", 0, 0),
                                   ("before-body", 1, 0), ("settled", 1, 1),
                                   ("sealed", 1, 1)):
        row = rows["success"]["sealed"] if name == "sealed" else rows[name]["row"]
        while remaining and remaining[0][0]["row"]["at"] <= row["at"]:
            proof, updated = remaining.pop(0)
            assert name in ("drained", "baseline", "before-body")
            before, after = proof["previous"], proof["row"]
            if before != last:
                advance(before, 1)
            assert before["admitted"] == after["admitted"] == admitted
            assert proof["phase"] in ("draining", "idle")
            cutoff = current.timer_due_ns
            if proof["phase"] == "draining":
                assert name == "drained" and (before["active"] or before["pending"])
                cutoff = current.plan.start_ns + current.plan.drain_ns
            else:
                assert before["active"] == before["pending"] == 0
                assert after["active"] == after["pending"] == 0
            begin, end, verified = proof["begin_ns"], proof["end_ns"], proof["verified_ns"]
            assert all(type(v) is int for v in (begin, end, verified))
            assert last["at"] <= updated.confirmed_ns <= begin <= after["at"] <= end <= verified < cutoff
            assert end - begin < 50_000_000 and after["at"] - last["at"] < 50_000_000
            assert verified - after["at"] < 50_000_000
            current = updated
            lease = list(current.plan.lease)
            revision += 1
            advance(after, 1)
        if row != last or name != "drained":
            advance(row, 1)
        if name == "drained" and current is not ARCHIVE:
            assert row["at"] < current.plan.start_ns + current.plan.drain_ns
        assert row["pending"] == 0 and row["active"] == sent - delivered
        assert row["admitted"] == admitted + sent
        assert row["completed"] == admitted - edge["unknown"] + delivered
    assert not remaining
    opened = rows["success"]["opened"]
    if current is not ARCHIVE:
        assert opened["at"] < current.timer_due_ns
    assert opened["at"] - last["at"] < 50_000_000
    advance(opened, 2)
    restored = rows["restored"]
    advance(restored["before"], 2)
    if restored.get("demand_gate") is not None:
        advance(restored["demand_gate"], 2)
        assert last["active"]
    advance(restored["gate"], 2)
    if current is not ARCHIVE:
        completed = restored["t"][1]
        assert type(completed) is int and last["at"] <= completed <= current.plan.deadline_ns
    assert last["admitted"] >= restored["before"]["admitted"] + 2
    assert last["completed"] >= restored["before"]["completed"] + 2
    return dict(historical=edge["unknown"], since_prepare=edge["unknown"] - unknown,
                before_close=admitted - edge["admitted"], drained=admitted - edge["completed"] - edge["unknown"],
                control_delivered=1, after_open=last["unknown"] - edge["unknown"])
