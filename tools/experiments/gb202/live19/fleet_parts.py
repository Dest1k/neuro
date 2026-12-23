"""Exact decomposition of a fleet elapsed-rate difference, card by card."""

from fractions import Fraction

if __package__:
    from . import group_rate as _group_rate
    from . import rate_parts as _rate_parts
else:
    import group_rate as _group_rate
    import rate_parts as _rate_parts


def fleet_parts(ranks, a, b):
    """Split B - A elapsed_hps into active-rate and duty effects.

    Pass two group_rate row mappings with the same ranks. Each card's
    active time is divided by its group's full elapsed time, including
    staggered starts and stops. rate_parts splits the change in each
    product of active speed and duty. The by_rank values and the totals
    are exact fractions. Establishing the cause of a change needs
    independent evidence.

    For active rates 4 and 1 and duties 1/4 and 3/4, the fleet delivers
    4 * 1/4 + 1 * 3/4 = 7/4. Multiplying the rate sum by the mean duty
    gives 5/2, an overestimate of 3/4.
    """
    a_group = _group_rate.group_rate(ranks, a)
    b_group = _group_rate.group_rate(ranks, b)

    active_effect = Fraction(0, 1)
    duty_effect = Fraction(0, 1)

    by_rank = {}
    for rank in ranks:
        row_a = a[rank]
        row_b = b[rank]
        card_a = {
            "work": row_a["tiles"] * _group_rate._HASHES_PER_TILE,
            "active_ns": row_a["active_ns"],
            "elapsed_ns": a_group["elapsed_ns"],
        }
        card_b = {
            "work": row_b["tiles"] * _group_rate._HASHES_PER_TILE,
            "active_ns": row_b["active_ns"],
            "elapsed_ns": b_group["elapsed_ns"],
        }
        parts = _rate_parts.rate_parts(card_a, card_b)
        by_rank[rank] = parts
        active_effect += parts["active_effect"]
        duty_effect += parts["duty_effect"]

    delta = b_group["elapsed_hps"] - a_group["elapsed_hps"]
    if active_effect + duty_effect != delta:
        raise ArithmeticError("inconsistent rate decomposition")
    return {
        "by_rank": by_rank,
        "delta": delta,
        "active_effect": active_effect,
        "duty_effect": duty_effect,
    }
