# SPDX-License-Identifier: MIT
"""Reconcile one pulse against the new entry marker and existing drain log."""
import re
from tools.fleet_drain import _record_bytes


def timing(card, *, revoke_ns):
    """Selected rank only. Clock is steady ns. Require a complete one-shot log.

    The caller binds revoke_ns to the earliest revocation cause. Zero work
    after a grant is a measured negative only with a real closing drain.
    """
    generation, output = card["generation"], card["output"]
    commands = card["commands"]
    events, counts = _record_bytes(output, commands, generation=generation,
                                   shutdown_ns=card.get("shutdown_ns"))
    def require(ok):
        if not ok:
            raise ValueError("unbound one-shot evidence")
    require(type(revoke_ns) is int and revoke_ns > 0)
    require(len(commands) == max(commands) - min(commands) + 1 and list(commands) == sorted(commands))
    positive = [seq for seq in commands if commands[seq][2]]
    require(len(positive) == 1)
    grant = positive[0]
    start, end, rate = commands[grant]
    require(rate == 1 and start <= end and start <= revoke_ns)
    require(grant - 1 in events and grant + 1 in events)
    lines = [line for line in output.splitlines(keepends=True) if b"NPREP" in line]
    require(len(lines) == 1)
    m = re.fullmatch(rb"NPREP1 ([1-9][0-9]{0,18}) ([1-9][0-9]{0,18}) ([a-f0-9]{32})\n", lines[0])
    require(m and m[3].decode() == generation)
    seq, ready = int(m[1]), int(m[2])
    require(seq in events and seq < grant and events[seq][-1] <= ready <= start)
    for h in range(seq, grant):
        require(h in counts and counts[h] == 0 and events[h][-1] <= commands[h+1][0])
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
