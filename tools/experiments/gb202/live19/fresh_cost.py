"""Summarize one completed observation without making admission decisions."""


def isolation_cost(m):
    """Split one isolation interval. Accept delivery or pre-resume BOOTTIME marks."""
    if type(m) is not dict:
        raise ValueError("missing isolation marks")
    start, listed, end = (m.get(k) for k in ("isolation_start", "isolation_listed", "isolation_end"))
    if (any(type(t) is not int for t in (start, listed, end))
            or not 0 <= start <= listed <= end):
        raise ValueError("invalid isolation marks")
    return dict(list_ns=listed - start, validate_ns=end - listed, total_ns=end - start)


def fresh_cost(m):
    """Return span costs for already parsed BOOTTIME labels.

    The engine branch is [engine_start, status_after) and the isolation branch
    is [isolation_start, isolation_end). Tails count only time from the other
    branch's end within the still-running branch, never a gap between them.
    """
    if type(m) is not dict:
        raise ValueError("input must be a dict")
    chain = (
        "begin", "protected", "settled", "marker", "engine_start",
        "status_before", "metrics", "status_after", "joined", "settled_after",
        "marker_after", "end",
    )
    for key in (*chain, "isolation_start", "isolation_end"):
        value = m.get(key)
        if type(value) is not int or value < 0:
            raise ValueError("labels must be non-negative exact ints")
    for earlier, later in zip(chain, chain[1:]):
        if m[earlier] > m[later]:
            raise ValueError("labels must be non-decreasing")
    if not m["marker"] <= m["isolation_start"] <= m["isolation_end"] <= m["joined"]:
        raise ValueError("isolation branch outside its bounds")

    engine_start = m["engine_start"]
    engine_end = m["status_after"]
    isolation_start = m["isolation_start"]
    isolation_end = m["isolation_end"]

    total_ns = m["end"] - m["begin"]
    engine_ns = engine_end - engine_start
    isolation_ns = isolation_end - isolation_start
    overlap_ns = max(
        0, min(engine_end, isolation_end) - max(engine_start, isolation_start)
    )
    union_ns = engine_ns + isolation_ns - overlap_ns
    engine_tail_ns = max(0, engine_end - max(engine_start, isolation_end))
    isolation_tail_ns = max(0, isolation_end - max(isolation_start, engine_end))

    return {
        "total_ns": total_ns,
        "engine_ns": engine_ns,
        "isolation_ns": isolation_ns,
        "overlap_ns": overlap_ns,
        "outside_ns": total_ns - union_ns,
        "engine_tail_ns": engine_tail_ns,
        "isolation_tail_ns": isolation_tail_ns,
    }


def fresh_breakdown(m):
    """Report the concurrent branches and an additive breakdown of the same interval.

    Nothing here runs on the grant path. Only complete BOOTTIME marks
    from a single observation may be passed. The part of isolation running
    alongside engine calls is already counted in those calls.
    """
    costs = fresh_cost(m)
    first = min(m["engine_start"], m["isolation_start"])
    last = max(m["status_after"], m["isolation_end"])
    outside_engine = costs["isolation_ns"] - costs["overlap_ns"]
    gap = (last - first) - costs["engine_ns"] - outside_engine
    parts = {
        "protect_before": m["protected"] - m["begin"],
        "settled_before": m["settled"] - m["protected"],
        "marker_before": m["marker"] - m["settled"],
        "dispatch": first - m["marker"],
        "status_before": m["status_before"] - m["engine_start"],
        "metrics": m["metrics"] - m["status_before"],
        "status_after": m["status_after"] - m["metrics"],
        "isolation_only": outside_engine,
        "between_branches": gap,
        "join": m["joined"] - last,
        "settled_after": m["settled_after"] - m["joined"],
        "marker_after": m["marker_after"] - m["settled_after"],
        "protect_after": m["end"] - m["marker_after"],
    }
    return {**costs, "parts_ns": parts}


def delivery_breakdown(finish_ns, settled_ns, spans):
    """Partition client finish to settled on one BOOTTIME clock, offline only.

    The parallel envelope already contains the engine, firewall, timer and
    verifier. Report the trailing firewall interval separately as a subset.
    A gap before that branch starts is never charged to it.
    """
    def valid(t):
        return type(t) is int and t >= 0

    if not valid(finish_ns) or not valid(settled_ns) or type(spans) is not dict:
        raise ValueError("invalid delivery marks")

    def interval(name):
        pair = spans.get(name)
        if (type(pair) not in (tuple, list) or len(pair) != 2
                or not all(map(valid, pair)) or pair[0] > pair[1]):
            raise ValueError(name)
        return pair

    parts = {}
    cursor = finish_ns
    for name in ("delivered", "wait", "parallel", "final_read"):
        start, end = interval(name)
        if start < cursor:
            raise ValueError(name)
        parts["before_" + name] = start - cursor
        parts[name] = end - start
        cursor = end
    if cursor > settled_ns:
        raise ValueError("settled before final read")
    parts["after_final_read"] = settled_ns - cursor

    lo, hi = interval("parallel")
    def branch(name, earliest=lo):
        start, end = interval(name)
        if not earliest <= start <= end <= hi:
            raise ValueError(name)
        return start, end

    engine = lo
    for name in ("status_before", "metrics", "status_after"):
        _, engine = branch(name, engine)
    last_other = max(engine, branch("timer")[1], branch("verifier")[1])
    start, end = branch("firewall")
    tail = max(0, end - max(start, last_other))
    return dict(total_ns=settled_ns - finish_ns, parts_ns=parts, firewall_tail_ns=tail)
