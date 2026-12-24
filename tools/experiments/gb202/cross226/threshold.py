"""Exact inverse resume-delay threshold on fixed free gaps. No measured delay is assumed."""
from fractions import Fraction

if __package__:
    from ..load211.load_model import Miner, useful_free_ns
else:
    from load211.load_model import Miner, useful_free_ns

NS = 1_000_000_000


def _fraction(value, name):
    if type(value) is bool or type(value) not in (int, float, Fraction):
        raise ValueError(name + " must be numeric")
    try:
        result = Fraction(str(value))
    except (ValueError, OverflowError) as error:
        raise ValueError(name + " must be finite") from error
    return result


def work(miner, gaps, delay_ns, busy_ns):
    """Retained accepted work on the same gaps and busy time at one fixed delay."""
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
    if (type(gaps) not in (tuple, list)
            or any(type(gap) not in (tuple, list) or len(gap) != 2
                   or any(type(value) is not int or value < 0 for value in gap)
                   or gap[0] > gap[1] for gap in gaps)):
        raise ValueError("gaps must be half-open integer-nanosecond intervals")
    if type(busy_ns) is not int or busy_ns < 0:
        raise ValueError("busy_ns must be nonnegative")
    durations = tuple(end - start for start, end in gaps)
    if not gaps or not any(durations):
        neuro_work = work(neuro, gaps, 0, busy_ns)
        srb_work = work(srb, gaps, 0, busy_ns)
        if neuro_work > srb_work:
            return dict(status="already_neuro", threshold_ns=None,
                        neuro_wins_from_ns=0, equality_ns=None, plateau_start_ns=None)
        return dict(status="no_solution", threshold_ns=None,
                    neuro_wins_from_ns=None, equality_ns=None,
                    plateau_start_ns=0 if neuro_work == srb_work else None)
    if _fraction(srb.active_rate, "srb.active_rate") == 0:
        neuro_work = work(neuro, gaps, 0, busy_ns)
        srb_work = work(srb, gaps, 0, busy_ns)
        if neuro_work > srb_work:
            return dict(status="already_neuro", threshold_ns=None,
                        neuro_wins_from_ns=0, equality_ns=None, plateau_start_ns=None)
        return dict(status="no_solution", threshold_ns=None,
                    neuro_wins_from_ns=None, equality_ns=None,
                    plateau_start_ns=0 if neuro_work == srb_work else None)

    neuro_free_ns = useful_free_ns(gaps, neuro.resume_ns)
    neuro_work = (_fraction(neuro.retained, "neuro.retained") *
                  (_fraction(neuro.active_rate, "neuro.active_rate") * neuro_free_ns
                   + _fraction(neuro.busy_rate, "neuro.busy_rate") * busy_ns))
    srb_busy = (_fraction(srb.retained, "srb.retained")
                * _fraction(srb.busy_rate, "srb.busy_rate") * busy_ns)
    target = (neuro_work - srb_busy) / (
        _fraction(srb.retained, "srb.retained") * _fraction(srb.active_rate, "srb.active_rate"))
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
    if target == total:
        return _threshold(Fraction(0), 1, 0)

    previous = 0
    previous_value = total
    for knot in sorted(set(durations)):
        if knot == 0:
            continue
        value = sum(max(0, gap - knot) for gap in durations)
        if value == target:
            return _threshold(Fraction(knot), knot + 1, knot)
        if previous_value > target > value:
            active = [gap for gap in durations if gap > previous]
            exact = Fraction(sum(active) - target, len(active))
            winning = exact.numerator // exact.denominator + 1
            equality = exact.numerator if exact.denominator == 1 else None
            return _threshold(exact, winning, equality)
        previous, previous_value = knot, value
    raise AssertionError("positive target must be bracketed by gap knots")


OPEN217_USEFUL_NS = {
    0: (9_523_000_000, 29_349_000_000),
    300_000_000: (8_623_000_000, 24_549_000_000),
    1_000_000_000: (6_523_000_000, 13_875_000_000),
    3_000_000_000: (2_455_000_000, 5_512_000_000),
    5_000_000_000: (283_000_000, 1_329_000_000),
}
OPEN217_NEURO_TIME_BOUNDS_NS = (8_623_000_000, 29_349_000_000)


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
