# SPDX-License-Identifier: MIT
"""Counterfactual retained work on shared, partially observed OPEN217 gaps."""
from fractions import Fraction
from pathlib import Path
import sys

if __package__:
    from .threshold import ENVELOPES, _fraction
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    from tools.experiments.gb202.cross226.threshold import ENVELOPES, _fraction


def _bounds(span, core, u, d, k):
    """Extrema of SRB minus NEURO, in equivalent ns at SRB net active rate.

    Assume d >= u and 0 < k < 1. Gaps total at most span; one contains core.
    A core of zero also allows no gaps. Actual counter histories can be tighter.
    """
    def advantage(g):
        return max(0, g - d) - k * max(0, g - u)

    def packed(x):
        # To minimize, truncate optional gaps at d, then pack to d first.
        full, extra = divmod(x, d)
        return full * (d - u) + max(0, extra - u)

    low = (advantage(core) - k * packed(span - core) if core > d
           else -k * packed(span))
    # A gap beyond d can absorb all other gaps at slope 1-k without loss.
    # Otherwise optional gaps are nonpositive. Check both ends of [core, span].
    return low, max(advantage(core), advantage(span))


def crossover(envelopes, neuro_ns, ratio_lo, ratio_hi):
    """Strict guarantees in integer ns for a fixed NEURO delay and net rate range."""
    k_min = _fraction(ratio_lo, "ratio_lo")
    k_max = _fraction(ratio_hi, "ratio_hi")
    if not 0 < k_min <= k_max < 1 or type(neuro_ns) is not int or neuro_ns < 0:
        raise ValueError("need a nonnegative delay and net ratios in (0,1)")
    slots = tuple(envelopes)
    if any(type(p) is not int or type(l) is not int or not 0 <= l <= p for p, l in slots):
        raise ValueError("invalid span or core length")
    if not any(l > neuro_ns for _, l in slots):
        raise ValueError("no guaranteed work for NEURO")

    def first(k, side):
        # For d <= u SRB wins. At max(span) only NEURO has guaranteed work.
        left, right = neuro_ns, max(p for p, _ in slots)
        while left + 1 < right:
            d = (left + right) // 2
            bound = sum(_bounds(p, l, neuro_ns, d, k)[side] for p, l in slots)
            if bound < 0 or (side == 0 and bound == 0):
                right = d
            else:
                left = d
        return right

    return dict(last_srb_certain_ns=first(k_max, 0) - 1,
                first_neuro_certain_ns=first(k_min, 1))


if __name__ == "__main__":
    print("rates_milli_th_s  retained_srb  neuro_ms  last_srb_ms  first_neuro_ms")
    for retained in (Fraction(98, 100), Fraction(1)):
        srb = 1_976_100 * retained
        for lo, hi in ((844_416, 847_242), (1_000_000, 1_000_000), (1_100_000, 1_100_000)):
            for ms in (300, 510):
                result = crossover(ENVELOPES, ms * 1_000_000, lo / srb, hi / srb)
                print((lo, hi), retained, ms, result["last_srb_certain_ns"] // 1_000_000,
                      -(-result["first_neuro_certain_ns"] // 1_000_000))
