"""Synthetic interval and parity cases, with exact comparisons."""

from fractions import Fraction
from itertools import combinations, combinations_with_replacement
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.idle_value import idle_gaps, required_ratio, useful_time


def parity(gaps, share=Fraction(98, 100)):
    return required_ratio(gaps, srb_delay=5, neuro_delay=0.1, retained=share)


class IdleValueTests(unittest.TestCase):
    def test_merge_and_trim(self):
        busy = [(7, 9), (0, 3), (15, 16), (2, 5), (1, 2), (0, 3), (9, 10)]
        self.assertEqual(idle_gaps(busy), [2, 5])
        self.assertEqual(idle_gaps([]), [])
        self.assertEqual(idle_gaps([(0, 9), (4, 6)]), [])

    def test_overlapping_requests_by_slot(self):
        # Independent oracle on a six-slot trace. Inspect each free slot
        # after a busy slot, without sorting or merging the requests.
        intervals = list(combinations(range(7), 2))
        for busy in combinations_with_replacement(intervals, 3):
            occupied = {t for a, b in busy for t in range(a, b)}
            slots = range(min(occupied), max(occupied) + 1)
            gaps = idle_gaps(reversed(busy))
            for delay in (0, 1, 2):
                count = sum(
                    all(t - offset not in occupied for offset in range(delay + 1)) for t in slots
                )
                self.assertEqual(useful_time(gaps, delay), count, (busy, delay))

    def test_no_production(self):
        for gaps in ([], [0], [0.1, 0.05]):
            self.assertIsNone(parity(gaps))
        self.assertEqual(parity([2, 5]), 0)
        self.assertEqual(useful_time([0, 2, 5], 5), 0)
        self.assertEqual(useful_time([2, 5], 0), 7)
        self.assertIsNone(required_ratio([2], srb_delay=1, neuro_delay=2, retained=1))

    def test_aggregate_is_ratio_of_totals(self):
        gaps = [2, 5, 10, 30, 60]
        self.assertEqual(useful_time(gaps, 5), 85)
        self.assertEqual(useful_time(gaps, 0.1), Fraction(213, 2))
        self.assertEqual(parity(iter(gaps)), Fraction(833, 1065))
        self.assertEqual(parity(gaps, 1), Fraction(170, 213))
        self.assertNotEqual(parity(gaps), sum(parity([g]) for g in gaps) / len(gaps))

    def test_same_mean_opposite_result(self):
        self.assertLess(parity([20, 20]), Fraction(3, 4))
        self.assertGreater(parity([2, 38]), Fraction(3, 4))

    def test_ties_and_both_sides(self):
        for rate, gross, net in (
            (70, Fraction(69, 4), Fraction(493, 30)),
            (75, Fraction(965, 46), Fraction(197, 10)),
            (85, Fraction(963, 26), Fraction(983, 30)),
            (90, Fraction(481, 8), Fraction(491, 10)),
        ):
            for t, f in ((gross, 0.98), (net, 1)):
                target = Fraction(rate, 100)
                self.assertEqual(parity([t], f), target)
                self.assertLess(parity([t - 1], f), target)
                self.assertGreater(parity([t + 1], f), target)

    def test_invalid_inputs(self):
        for x in (True, -1, float("inf"), float("nan"), "5", None):
            with self.assertRaises(ValueError):
                parity([x])
            with self.assertRaises(ValueError):
                useful_time([1], x)
        for f in (0, 1.01, False):
            with self.assertRaises(ValueError):
                parity([2, 10], f)
        for interval in ((2, 1), (2, 2)):
            with self.assertRaises(ValueError):
                idle_gaps([interval])


if __name__ == "__main__":
    unittest.main()
