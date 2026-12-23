# SPDX-License-Identifier: MIT
"""Disjoint worker-clock intervals from an already replayed WIDE118 result."""


def split(result):
    """Report one lifetime per device. Do not mix in gateway clock readings."""
    _, warm, hold, resume, final = result["phases"]
    begin = result["frames"][0]["start_ns"]
    end = result["writer_closed_ns"]
    demand, idle = hold["request_in_ns"], hold["request_end_ns"]
    grant = result["frames"][resume["frame"]]["start_ns"]
    ranks = tuple(str(i) for i in range(len(result["devices"])))
    if not ranks or set(ranks) != set(result["active_ns"]):
        raise ValueError("incomplete group")
    rows = {}
    for rank in ranks:
        first = warm["workers"][rank]["first_admitted_ns"]
        last = hold["workers"][rank]["done_ns"]
        admit = resume["workers"][rank]["first_admitted_ns"]
        done = final["workers"][rank]["done_ns"]
        if (any(type(v) is not int for v in (begin, first, demand, last, idle, grant, admit, done, end))
                or not (0 <= begin <= first <= min(last, demand)
                        and max(last, demand) <= idle <= grant <= admit < done <= end)):
            raise ValueError("inconsistent monotonic phases")
        parts = dict(startup=first-begin, active=last-first+done-admit,
                     before_demand=max(demand-last, 0), service=idle-max(last, demand),
                     idle_to_grant=grant-idle, grant_to_admit=admit-grant,
                     shutdown=end-done)
        if (parts["active"] != result["active_ns"][rank]
                or sum(parts.values()) != result["elapsed_ns"]):
            raise ValueError("time budget mismatch")
        rows[rank] = parts
    return rows
