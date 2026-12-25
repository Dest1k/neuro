# SPDX-License-Identifier: MIT
"""Project an already verified four-rank NDRAIN2 and D/E record onto yield times.

The input comes from a single pulse and a single CLOCK_MONOTONIC domain.
The caller authenticates operation, device, generation and command identities.
A delayed writer can return after its reader has already acknowledged HOLD.
The 5 ms clock starts at the shared revocation decision, before any rank write.
"""
ACK_BUDGET_NS = 5_000_000
DE_BUDGET_NS = 300_000_000
RANKS = ("0", "1", "2", "3")


def _need(condition):
    if not condition:
        raise ValueError("invalid or incomplete TP4 yield record")


def _time(value, *, optional=False):
    _need(type(value) is int and (0 if optional else 1) <= value < 2**63)
    return value


def _rank(revoke, card):
    _need(type(card) is dict and type(card.get("exit")) is int and card["exit"] == 0
          and card.get("drained") is True and card.get("barrier") is True)
    t = card.get("timings")
    _need(type(t) is dict)
    hold, end, seen, ack = (_time(t.get(k)) for k in
                             ("hold_ns", "hold_end_ns", "seen_ns", "ack_ns"))
    done = _time(t.get("done_ns"), optional=True)
    reset, release = (_time(card.get(k)) for k in ("reset_ns", "release_ns"))
    _need(revoke <= hold <= seen <= ack <= reset <= release
          and hold <= end <= reset and done <= seen)
    if "revoke_to_ack_ns" in t:
        _need(_time(t["revoke_to_ack_ns"], optional=True) == ack - revoke)
    if "tiles" in card:
        _need(bool(_time(card["tiles"], optional=True)) == bool(done))
    return dict(write_interval_ns=end - hold, dispatch_ns=hold - revoke,
                seen_delay_ns=seen - hold, ack_delay_ns=ack - seen,
                revoke_to_ack_ns=ack - revoke, revoke_to_release_ns=release - revoke,
                completion_wait_ns=max(0, done - revoke) if done else None,
                reset_to_release_ns=release - reset)


def analyze_revoke_pulse(revoke_ns, cards):
    """Report each stage and worst observed times. None means no completed work."""
    _time(revoke_ns)
    _need(type(cards) is dict and set(cards) == set(RANKS))
    rows = {r: _rank(revoke_ns, cards[r]) for r in RANKS}
    maximum = {k: max((row[k] for row in rows.values() if row[k] is not None), default=None)
               for k in rows["0"]}
    margins = {}
    for kind, field, budget in (("ack", "revoke_to_ack_ns", ACK_BUDGET_NS),
                                ("de", "reset_to_release_ns", DE_BUDGET_NS)):
        margin = budget - maximum[field]
        margins[kind] = dict(worst_card=max(RANKS, key=lambda r: rows[r][field]),
                             worst_margin_ns=margin, within_budget=margin >= 0)
    return dict(cards=rows, maximum=maximum, margins=margins)
