#!/usr/bin/env python3
"""Diagnose order effects in the already validated 10-pair mirrored means.

For a fixed shape in gb202_probe.cu the mirrored steps are 2k, 2k+1,
2k+1, 2k. Rotation changes k but preserves parity. The primary kernel A
runs for odd (step + pair), so zero-based pair 0 starts with B (BAAB).
A positive 100*(A/B - 1) means B's duration is smaller. Individual visit
times cannot be recovered from the means. Use the original pair order.
"""

from collections.abc import Mapping
from math import isfinite
from numbers import Real
from statistics import median

PTXAS = ("ptxas_o3", "ptxas_o1")
STRIPE = ("stripe2", "stripe3")


def _durations(values, name):
    if not isinstance(values, (list, tuple)) or len(values) != 10:
        raise ValueError(f"{name}: expected exactly 10 pair durations")
    result = []
    for i, value in enumerate(values):
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError(f"{name}[{i}]: non-numeric duration")
        try:
            number = float(value)
        except (OverflowError, ValueError):
            raise ValueError(f"{name}[{i}]: non-finite duration") from None
        if not isfinite(number) or number <= 0:
            raise ValueError(f"{name}[{i}]: non-positive or non-finite duration")
        result.append(number)
    return result


def diagnose(times):
    """Return descriptive order statistics for one strict PTXAS or STRIPE pair.

    times must contain exactly the two keys of one pair, each with 10 positive
    finite durations.  No acceptance, winner or causal conclusion is made.
    """
    if not isinstance(times, Mapping):
        raise ValueError("times must be a mapping")
    keys = set(times)
    if keys == set(PTXAS):
        pair, first, second = "PTXAS", PTXAS[0], PTXAS[1]
    elif keys == set(STRIPE):
        pair, first, second = "STRIPE", STRIPE[0], STRIPE[1]
    else:
        raise ValueError("times must contain exactly PTXAS or exactly STRIPE")
    a = _durations(times[first], first)
    b = _durations(times[second], second)
    deltas = []
    for x, y in zip(a, b):
        ratio = x / y
        delta = 100.0 * (ratio - 1.0)
        if ratio == 0 or not isfinite(delta):
            raise ValueError("unrepresentable duration ratio or percentage")
        deltas.append(delta)
    baab_median = median(deltas[0::2])
    abba_median = median(deltas[1::2])
    return {
        "pair": pair,
        "A": first,
        "B": second,
        "sign": "100*(A/B-1)",
        "abba_median_pct": abba_median,
        "baab_median_pct": baab_median,
        "first5_median_pct": median(deltas[:5]),
        "last5_median_pct": median(deltas[-5:]),
        "abba_minus_baab_pp": abba_median - baab_median,
        "individual_visits_recoverable": False,
    }


def _pair_times(pair, even_positive):
    a, b = [], []
    for i in range(10):
        positive = (i % 2 == 0) == even_positive
        a.append(110.0 if positive else 90.0)
        b.append(100.0)
    return {pair[0]: a, pair[1]: b}


def _close(x, y):
    return abs(x - y) < 1e-9


def _must_reject(fn, message):
    try:
        fn()
    except ValueError:
        return True
    raise AssertionError(message)


def _test():
    checks = 0

    def check(value, message):
        nonlocal checks
        if not value:
            raise AssertionError(message)
        checks += 1

    # Same all-pairs median (0), opposite ABBA/BAAB effects and opposite sign.
    for even_positive in (True, False):
        expected_abba = -10.0 if even_positive else 10.0
        expected_first5 = -expected_abba
        expected_last5 = expected_abba
        for pair in (PTXAS, STRIPE):
            raw = _pair_times(pair, even_positive)
            d = diagnose(raw)
            check(d["pair"] == ("PTXAS" if pair is PTXAS else "STRIPE"), "pair name")
            check(_close(d["abba_median_pct"], expected_abba), "ABBA median")
            check(_close(d["baab_median_pct"], -expected_abba), "BAAB median")
            check(_close(d["first5_median_pct"], expected_first5), "first five")
            check(_close(d["last5_median_pct"], expected_last5), "last five")
            check(
                _close(d["abba_minus_baab_pp"], 2 * expected_abba), "order gap in percentage points"
            )
            check(
                d["individual_visits_recoverable"] is False,
                "visit means preserve no separate visits",
            )
            # Both datasets have the same overall median (zero).
            deltas = [100.0 * (x / y - 1.0) for x, y in zip(raw[pair[0]], raw[pair[1]])]
            check(_close(median(deltas), 0.0), "common overall median")
            # A common +100 shift changes ratios, not an absolute-time rule.
            shifted = {name: [v + 100.0 for v in vals] for name, vals in raw.items()}
            shifted_result = diagnose(shifted)
            check(
                _close(shifted_result["abba_minus_baab_pp"], expected_abba),
                "time shift changes ratios",
            )

    # Strict input validation.
    good = _pair_times(PTXAS, True)
    bad_length = {PTXAS[0]: good[PTXAS[0]][:9], PTXAS[1]: good[PTXAS[1]]}
    check(_must_reject(lambda: diagnose(bad_length), "length error"), "9 pairs accepted")
    check(_must_reject(lambda: diagnose([]), "non-mapping error"), "list accepted")
    for bad in (0.0, -1.0, float("inf"), float("-inf"), float("nan"), "1", None, True):
        bad_times = {PTXAS[0]: list(good[PTXAS[0]]), PTXAS[1]: list(good[PTXAS[1]])}
        bad_times[PTXAS[0]][0] = bad
        check(
            _must_reject(lambda: diagnose(bad_times), f"bad value {bad!r}"),
            "invalid duration accepted",
        )
    mixed = {**good, **_pair_times(STRIPE, True)}
    check(_must_reject(lambda: diagnose(mixed), "mixed pairs error"), "mixed PTXAS/STRIPE accepted")
    extra = {**good, "transcript": [100.0] * 10}
    check(_must_reject(lambda: diagnose(extra), "extra key error"), "extra key accepted")
    print(f"pair_order synthetic tests ok: {checks} checks")


if __name__ == "__main__":
    _test()
