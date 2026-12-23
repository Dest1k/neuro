# SPDX-License-Identifier: MIT
import math


def equivalent(low_ths, high_ths, reference_ths, *, cards=4, tiles=61440,
               hashes_per_tile=524288, goals=(1000, 1100)):
    """Return throughput-equivalent attempt intervals in microseconds.

    All rates are aggregate TH/s over all cards. One attempt interval contains
    cards * tiles * hashes_per_tile hashes, so its analytic equivalent is
    work / (aggregate_ths * 1e6) microseconds. These are equivalent intervals
    per attempt derived from throughput, not measured latencies or GPU timings.

    observed_us is the ascending pair (equivalent at high_ths, equivalent at
    low_ths), delta_us is observed_us - reference_us (also ascending), goal_us
    lists target equivalents in goals order, and each save_us entry is the
    ascending pair max(0, current - target) at the two observed endpoints.
    """
    for value in (cards, tiles, hashes_per_tile):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("cards, tiles and hashes_per_tile must be positive ints")

    for value in (low_ths, high_ths, reference_ths):
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                value <= 0 or (isinstance(value, float) and not math.isfinite(value))):
            raise ValueError("throughput arguments must be positive finite numbers")
    if low_ths > high_ths:
        raise ValueError("low_ths must not exceed high_ths")

    try:
        goal_iterator = iter(goals)
    except TypeError:
        raise ValueError("goals must be an iterable of positive finite numbers") from None
    validated_goals = []
    for goal in goal_iterator:
        if (isinstance(goal, bool) or not isinstance(goal, (int, float)) or
                goal <= 0 or (isinstance(goal, float) and not math.isfinite(goal))):
            raise ValueError("goals must contain positive finite numbers")
        validated_goals.append(goal)

    work = cards * tiles * hashes_per_tile
    high_us = work / (high_ths * 1_000_000.0)
    low_us = work / (low_ths * 1_000_000.0)
    reference_us = work / (reference_ths * 1_000_000.0)
    observed_us = (high_us, low_us)
    delta_us = (high_us - reference_us, low_us - reference_us)

    goal_us = []
    save_us = []
    for goal in validated_goals:
        target_us = work / (goal * 1_000_000.0)
        goal_us.append(target_us)
        save_us.append((
            max(0.0, high_us - target_us),
            max(0.0, low_us - target_us),
        ))

    return {
        "reference_us": reference_us,
        "observed_us": observed_us,
        "delta_us": delta_us,
        "goal_us": goal_us,
        "save_us": save_us,
    }
