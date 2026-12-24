# SPDX-License-Identifier: MIT
"""Independent small integer histories including hidden turnover and equality."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.cross226.shared import ENVELOPES, _bounds, crossover
from tools.experiments.gb202.cross226.threshold import OPEN217_USEFUL_NS


def partitions(room, minimum=1):
    yield ()
    for length in range(minimum, room + 1):
        for rest in partitions(room - length, length):
            yield (length, *rest)


def direct(gaps, u, d, k):
    return sum(max(g - d, 0) - k * max(g - u, 0) for g in gaps)


class Shared(unittest.TestCase):
    def test_packed_bounds(self):
        for p in range(9):
            for l in range(p + 1):
                cases = [g for g in partitions(p) if max(g, default=0) >= l]
                for d in range(1, p + 2):
                    for u in range(d + 1):
                        for k in (Fraction(1, 4), Fraction(2, 3)):
                            v = [direct(g, u, d, k) for g in cases]
                            self.assertEqual(_bounds(p, l, u, d, k), (min(v), max(v)))

    def test_combined_thresholds(self):
        for u in (0, 1, 2):
            for lo, hi in [(Fraction(1, 3), Fraction(2, 3)), (Fraction(1, 2),) * 2]:
                for core in (3, 5):
                    cases = [a + b for a in partitions(5) if max(a, default=0) >= core
                             for b in partitions(4)]
                    lows = [min(direct(g, u, d, hi) for g in cases) for d in range(6)]
                    highs = [max(direct(g, u, d, lo) for g in cases) for d in range(6)]
                    got = crossover(((5, core), (4, 0)), u, lo, hi)
                    self.assertEqual(got["last_srb_certain_ns"], max(i for i, v in enumerate(lows) if v > 0))
                    self.assertEqual(got["first_neuro_certain_ns"], min(i for i, v in enumerate(highs) if v < 0))

    def test_strict(self):
        self.assertEqual(crossover([(6, 6)], 2, 0.5, 0.5),
                         dict(last_srb_certain_ns=3, first_neuro_certain_ns=5))
        for args in (([], 1, .2, .5), ([(6, 2)], 2, .2, .5), ([(5, 6)], 2, .2, .5),
                     ([(5, 5)], 1, .5, .2), ([(5, 5)], 1, .5, 1), ([(5, 5)], -1, .5, .5)):
            with self.assertRaises(ValueError):
                crossover(*args)

    def test_open217(self):
        self.assertEqual(len(ENVELOPES), 16)
        self.assertEqual(OPEN217_USEFUL_NS, {
            0: (9_523_248_998, 29_349_161_911),
            300_000_000: (8_623_248_998, 24_549_161_911),
            1_000_000_000: (6_523_248_998, 13_875_347_534),
            3_000_000_000: (2_454_761_930, 5_512_195_701),
            5_000_000_000: (283_007_686, 1_328_573_388),
        })
        got = crossover(ENVELOPES, 300_000_000, Fraction(844416, 1936578), Fraction(847242, 1936578))
        self.assertEqual(got["last_srb_certain_ns"] // 1_000_000, 644)
        self.assertEqual(-(-got["first_neuro_certain_ns"] // 1_000_000), 3158)


if __name__ == "__main__":
    unittest.main()
