# SPDX-License-Identifier: MIT
"""Exact inverse resume-delay threshold on fixed free gaps. No measured delay is assumed."""
from fractions import Fraction

if __package__:
    from ..load211.load_model import useful_free_ns
else:
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    from tools.experiments.gb202.load211.load_model import useful_free_ns

NS = 1_000_000_000


def _fraction(value, name):
    if type(value) is bool or type(value) not in (int, float, Fraction):
        raise ValueError(name + " must be numeric")
    try:
        result = Fraction(str(value))
    except (ValueError, OverflowError) as error:
        raise ValueError(name + " must be finite") from error
    return result


def _checked(gaps):
    """One sequence of disjoint free intervals, split only by actual demand."""
    try:
        gaps = tuple(gaps)
    except TypeError as exc:
        raise ValueError("expected free intervals") from exc
    previous = 0
    for gap in gaps:
        if (type(gap) not in (tuple, list) or len(gap) != 2
                or any(type(value) is not int for value in gap)
                or not previous <= gap[0] <= gap[1]):
            raise ValueError("expected ordered disjoint nonnegative intervals in ns")
        previous = gap[1]
    return gaps


def work(miner, gaps, delay_ns, busy_ns):
    """Modelled retained work on the same gaps and busy time at one fixed delay."""
    return _work(miner, _checked(gaps), delay_ns, busy_ns)


def _work(miner, gaps, delay_ns, busy_ns):
    if type(delay_ns) is not int or delay_ns < 0 or type(busy_ns) is not int or busy_ns < 0:
        raise ValueError("invalid delay or busy duration")
    free_ns = useful_free_ns(gaps, delay_ns)
    gross = (_fraction(miner.busy_rate, "busy_rate") * Fraction(busy_ns, NS)
             + _fraction(miner.active_rate, "active_rate") * Fraction(free_ns, NS))
    return _fraction(miner.retained, "retained") * gross


def _threshold(value, neuro_wins_from_ns, equality_ns=None):
    return dict(status="threshold", threshold_ns=value,
                neuro_wins_from_ns=neuro_wins_from_ns, equality_ns=equality_ns,
                plateau_start_ns=None)


def inverse_threshold(gaps, neuro, srb, busy_ns=0):
    """Invert SRB useful time exactly; strict NEURO victory is reported separately."""
    gaps = _checked(gaps)
    durations = sorted(end - start for start, end in gaps if end > start)
    neuro_work = _work(neuro, gaps, neuro.resume_ns, busy_ns) * NS
    srb_busy = _work(srb, (), 0, busy_ns) * NS
    rate = _fraction(srb.retained, "srb.retained") * _fraction(srb.active_rate, "srb.active_rate")
    if not durations or not rate:
        if neuro_work > srb_busy:
            return dict(status="already_neuro", threshold_ns=None,
                        neuro_wins_from_ns=0, equality_ns=None, plateau_start_ns=None)
        return dict(status="no_solution", threshold_ns=None,
                    neuro_wins_from_ns=None, equality_ns=None,
                    plateau_start_ns=0 if neuro_work == srb_busy else None)

    target = (neuro_work - srb_busy) / rate
    total = sum(durations)
    if target < 0:
        return dict(status="no_solution", threshold_ns=None,
                    neuro_wins_from_ns=None, equality_ns=None, plateau_start_ns=None)
    if target == 0:
        return dict(status="no_solution", threshold_ns=None,
                    neuro_wins_from_ns=None, equality_ns=None, plateau_start_ns=max(durations))
    if target > total:
        return dict(status="already_neuro", threshold_ns=None,
                    neuro_wins_from_ns=0, equality_ns=None, plateau_start_ns=None)
    # Between knots only the longer gaps still contribute, each with slope -1.
    remaining = total
    for index, length in enumerate(durations):
        count = len(durations) - index
        if remaining - count * length <= target:
            exact = (remaining - target) / count
            winning = exact.numerator // exact.denominator + 1
            equality = exact.numerator if exact.denominator == 1 else None
            return _threshold(exact, winning, equality)
        remaining -= length
    raise AssertionError("positive target must be bracketed by gap knots")


# OPEN217. Sorted durations only. Both captures start with demand.
# (possible idle span, length of its single guaranteed idle core or zero).
ENVELOPES = (
    (6_187_247_621, 5_283_007_686),
    (5_141_325_767, 3_171_754_244),
    (3_183_622_313, 1_068_487_068),
    (2_127_256_089, 0),
    (1_996_396_801, 0),
    (1_067_012_725, 0),
    (1_066_989_800, 0),
    (1_058_690_280, 0),
    (1_046_806_138, 0),
    (936_982_337, 0),
    (932_146_880, 0),
    (928_017_331, 0),
    (921_850_571, 0),
    (921_429_175, 0),
    (917_574_560, 0),
    (915_813_523, 0),
)
OPEN217_USEFUL_NS = {
    delay: tuple(sum(max(0, pair[k] - delay) for pair in ENVELOPES) for k in (1, 0))
    for delay in (0, 300_000_000, NS, 3 * NS, 5 * NS)
}
OPEN217_NEURO_TIME_BOUNDS_NS = (OPEN217_USEFUL_NS[300_000_000][0], OPEN217_USEFUL_NS[0][1])


def open217_bounds(ratio_lo, ratio_hi, retained=1):
    """Classify only published knots; no interpolation or exact trace is inferred."""
    ratio_lo = _fraction(ratio_lo, "ratio_lo")
    ratio_hi = _fraction(ratio_hi, "ratio_hi")
    retained = _fraction(retained, "retained")
    if not 0 < ratio_lo <= ratio_hi or not 0 < retained <= 1:
        raise ValueError("invalid rate ratio or retained share")
    neuro_lo, neuro_hi = OPEN217_NEURO_TIME_BOUNDS_NS
    target_lo = ratio_lo * neuro_lo / retained
    target_hi = ratio_hi * neuro_hi / retained
    rows = []
    first_neuro = None
    for delay_ns, (srb_lo, srb_hi) in sorted(OPEN217_USEFUL_NS.items()):
        if srb_hi < target_lo:
            outcome = "neuro"
            if first_neuro is None:
                first_neuro = delay_ns
        elif srb_lo > target_hi:
            outcome = "srb"
        else:
            outcome = "indeterminate"
        rows.append(dict(delay_ns=delay_ns, outcome=outcome,
                         srb_time_bounds_ns=(srb_lo, srb_hi)))
    before = [row["delay_ns"] for row in rows
              if first_neuro is not None and row["delay_ns"] < first_neuro]
    return dict(target_time_bounds_ns=(target_lo, target_hi), knots=rows,
                certain_neuro_from_ns=first_neuro,
                uncertain_through_ns=max(before) if before else None)
