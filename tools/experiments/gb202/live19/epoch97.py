"""Close one completed two-request GroupHold through the existing RequestGate.

The caller retains fresh delivery, engine-idle and hardware evidence. This
helper publishes nothing and grants no admission or hardware access.
"""

from group_hold import GroupHold


def close_pair(gate, hold):
    """Return the epoch and revision that a single resumed publication must match."""
    if (type(hold) is not GroupHold or hold.failed or hold.remaining != 0
            or len(hold.tickets) != 2):
        raise ValueError("complete pair required")
    tickets = hold.tickets
    with gate._lock:
        if gate._epoch != tickets[-1].epoch:
            raise ValueError("changed request group")
        expected = gate._epoch, gate._revision + len(tickets)
    gate.end_group(tickets)
    with gate._lock:
        if (gate.failed or gate._open or gate._pending or gate._uncertain
                or gate._policy.duty
                or (gate._epoch, gate._revision) != expected):
            raise ValueError("changed request group")
    return expected
