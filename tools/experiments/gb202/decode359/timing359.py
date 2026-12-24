# SPDX-License-Identifier: MIT
"""Reconcile one pulse against the new entry marker and existing drain log."""
import re
from tools.fleet_drain import _ns, _record_bytes


def timing(card, *, revoke_ns):
    """Selected rank only. Clock is steady ns. Require a complete one-shot log.

    The caller binds revoke_ns to the earliest revocation cause. Zero work
    after a grant is a measured negative only with a real closing drain.
    """
    generation, output = card["generation"], card["output"]
    commands = card["commands"]

    def require(ok):
        if not ok:
            raise ValueError("unbound one-shot evidence")

    require(_ns(revoke_ns) and revoke_ns > 0 and type(commands) is dict and commands)
    previous_seq, previous_end = None, 0
    for seq, frame in commands.items():
        require(_ns(seq) and seq > 0 and (previous_seq is None or seq == previous_seq + 1))
        require(type(frame) in (tuple, list) and len(frame) == 3 and all(map(_ns, frame)))
        start, end, rate = frame
        require(previous_end <= start <= end and rate in (0, 1))
        previous_seq, previous_end = seq, end

    events, counts = _record_bytes(output, commands, generation=generation,
                                   shutdown_ns=card.get("shutdown_ns"))
    positive = [seq for seq in commands if commands[seq][2]]
    require(len(positive) == 1)
    grant = positive[0]
    start = commands[grant][0]
    require(start <= revoke_ns)
    require(grant - 1 in events and grant + 1 in events)
    # A missing drain within the recorded warm-up or closing sequence
    # cannot be treated as an observed HOLD.
    require(all(seq == grant or seq in counts for seq in commands))
    lines = [line for line in output.splitlines(keepends=True) if b"NPREP" in line]
    require(len(lines) == 1)
    m = re.fullmatch(rb"NPREP1 ([1-9][0-9]{0,18}) ([1-9][0-9]{0,18}) ([a-f0-9]{32})\n", lines[0])
    require(m and m[3].decode() == generation)
    seq, ready = int(m[1]), int(m[2])
    require(seq in events and seq < grant and events[seq][-1] <= ready <= start)
    for h in range(seq, grant):
        require(h in counts and counts[h] == 0 and events[h][-1] <= commands[h+1][0])
        if h > seq:
            require(ready <= events[h][0])  # Same chronology as Publisher._ready.
    seen, admit, submit, done, ack = events[grant + 1]
    require(revoke_ns <= commands[grant + 1][0] <= seen <= ack)
    if grant in events:
        require(events[grant] == [done, admit, 0] and start <= admit <= submit <= done)
    else:
        require(admit == submit == done == counts[grant + 1] == 0)
    return dict(prepared_to_grant_ns=start - ready,
                grant_to_admit_ns=admit - start if admit else None,
                grant_to_completion_ns=done - start if done else None,
                revoke_to_seen_ns=seen - revoke_ns, revoke_to_ack_ns=ack - revoke_ns,
                outstanding_ns=max(0, done - revoke_ns), tiles=counts[grant + 1])
