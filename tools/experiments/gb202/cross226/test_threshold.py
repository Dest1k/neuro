# SPDX-License-Identifier: MIT
"""Exact synthetic inverse-threshold tests; no measured resume delays."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from tools.experiments.gb202.cross226.threshold import inverse_threshold, open217_bounds, work
from tools.experiments.gb202.load211.load_model import Miner


def gaps(*values):
    start = 0
    out = []
    for value in values:
        out.append((start, start + value))
        start += value + 1
    return out


def miner(active, resume=0, retained=1, busy=0):
    return Miner(active_rate=active, resume_ns=resume, retained=retained, busy_rate=busy)


def fixed_work(miner, gaps, busy_ns=0):
    return work(miner, gaps, miner.resume_ns, busy_ns)


class InverseThreshold(unittest.TestCase):
    def test_exact_integer_threshold_and_rounding(self):
        neuro, srb = miner(40), miner(100)
        got = inverse_threshold(gaps(100), neuro, srb)
        self.assertEqual(got["status"], "threshold")
        self.assertEqual(got["threshold_ns"], 60)
        self.assertEqual(got["neuro_wins_from_ns"], 61)
        self.assertEqual(got["equality_ns"], 60)
        self.assertEqual(fixed_work(neuro, gaps(100)), work(srb, gaps(100), 60, 0))
        self.assertGreater(fixed_work(neuro, gaps(100)), work(srb, gaps(100), 61, 0))

    def test_fractional_between_knots(self):
        neuro, srb = miner(Fraction(650, 7), resume=10), miner(100)
        got = inverse_threshold(gaps(10, 30, 60), neuro, srb)
        self.assertEqual(got["threshold_ns"], Fraction(25, 2))
        self.assertEqual(got["neuro_wins_from_ns"], 13)
        self.assertIsNone(got["equality_ns"])
        self.assertLess(fixed_work(neuro, gaps(10, 30, 60)),
                        work(srb, gaps(10, 30, 60), 12, 0))
        self.assertGreater(fixed_work(neuro, gaps(10, 30, 60)),
                           work(srb, gaps(10, 30, 60), 13, 0))

    def test_exact_knot(self):
        got = inverse_threshold(gaps(10, 30, 60), miner(100, resume=10), miner(100))
        self.assertEqual(got["threshold_ns"], 10)
        self.assertEqual(got["neuro_wins_from_ns"], 11)
        self.assertEqual(got["equality_ns"], 10)

    def test_fee_and_busy_work(self):
        neuro = miner(10, retained=1, busy=0)
        srb = miner(100, retained=Fraction(1, 2), busy=4)
        got = inverse_threshold(gaps(100), neuro, srb, busy_ns=20)
        self.assertEqual(got["threshold_ns"], Fraction(404, 5))
        self.assertEqual(got["neuro_wins_from_ns"], 81)
        self.assertLess(fixed_work(neuro, gaps(100), 20), work(srb, gaps(100), 80, 20))
        self.assertGreater(fixed_work(neuro, gaps(100), 20), work(srb, gaps(100), 81, 20))

    def test_already_neuro_and_zero_threshold(self):
        got = inverse_threshold(gaps(100), miner(1000), miner(100))
        self.assertEqual(got["status"], "already_neuro")
        self.assertEqual(got["neuro_wins_from_ns"], 0)
        got = inverse_threshold(gaps(1, 2, 3), miner(100), miner(100))
        self.assertEqual(got["status"], "threshold")
        self.assertEqual(got["threshold_ns"], 0)
        self.assertEqual(got["neuro_wins_from_ns"], 1)
        self.assertEqual(got["equality_ns"], 0)

    def test_negative_target_has_no_solution(self):
        neuro = miner(1, busy=0)
        srb = miner(100, busy=200)
        got = inverse_threshold(gaps(100), neuro, srb, busy_ns=20)
        self.assertEqual(got["status"], "no_solution")
        self.assertIsNone(got["plateau_start_ns"])

    def test_zero_target_is_only_plateau(self):
        got = inverse_threshold(gaps(100), miner(0), miner(100))
        self.assertEqual(got["status"], "no_solution")
        self.assertEqual(got["plateau_start_ns"], 100)

    def test_zero_srb_rate_and_no_gaps(self):
        got = inverse_threshold(gaps(100), miner(0, busy=2), miner(0, busy=1), busy_ns=10)
        self.assertEqual(got["status"], "already_neuro")
        got = inverse_threshold(gaps(100), miner(0), miner(0))
        self.assertEqual(got["status"], "no_solution")
        self.assertEqual(got["plateau_start_ns"], 0)
        got = inverse_threshold([], miner(1, busy=1), miner(0), busy_ns=10)
        self.assertEqual(got["status"], "already_neuro")
        got = inverse_threshold([], miner(0), miner(1, busy=1), busy_ns=10)
        self.assertEqual(got["status"], "no_solution")
        self.assertIsNone(got["plateau_start_ns"])

    def test_zero_srb_rate_still_charges_neuro_restart(self):
        got = inverse_threshold(gaps(1), miner(1, resume=1), miner(0))
        self.assertEqual((got["status"], got["plateau_start_ns"]), ("no_solution", 0))
        got = inverse_threshold(gaps(1), miner(9, resume=1), miner(0, busy=1), busy_ns=1)
        self.assertEqual((got["status"], got["plateau_start_ns"]), ("no_solution", None))

    def test_direct_enumeration(self):
        from itertools import product
        for lengths in product(range(4), repeat=3):
            for n, s, u, busy in product(range(3), range(3), range(4), range(2)):
                got = inverse_threshold(iter(gaps(*lengths)), miner(n, u, busy=1),
                                        miner(s, busy=2), busy)
                target = n * sum(max(0, g - u) for g in lengths) + busy
                deltas = [target - s * sum(max(0, g - d) for g in lengths) - 2*busy
                          for d in range(5)]
                first = next((d for d, v in enumerate(deltas) if v > 0), None)
                self.assertEqual(got["neuro_wins_from_ns"], first)
                ties = [d for d, v in enumerate(deltas) if not v]
                self.assertEqual(got["plateau_start_ns"], ties[0] if ties and 4 in ties else None)
                self.assertEqual(got["equality_ns"], ties[0] if ties and 4 not in ties else None)

    def test_validation(self):
        for bad in ([(-1, 3)], [(3, 1)], [(True, 1)], [(0, 2), (1, 3)], None):
            with self.assertRaises(ValueError):
                work(miner(1), bad, 0, 0)
            with self.assertRaises(ValueError):
                inverse_threshold(bad, miner(1), miner(1))

        for value in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                inverse_threshold([(0, value)], miner(1), miner(1))
        with self.assertRaises(ValueError):
            inverse_threshold(gaps(1), miner(1), miner(1), busy_ns=-1)
        with self.assertRaises(ValueError):
            inverse_threshold(gaps(1), miner(float("nan")), miner(1))


class Open217Bounds(unittest.TestCase):
    def test_b39_and_one_ph_s_have_only_a_conservative_upper_bound(self):
        for lo, hi in ((Fraction(844416, 1000000), Fraction(847242, 1000000)),
                       (Fraction(844416, 1100000), Fraction(847242, 1100000)),
                       (Fraction(1), Fraction(1)), (Fraction(11, 10), Fraction(11, 10))):
            got = open217_bounds(lo, hi, Fraction(98, 100))
            self.assertEqual(got["certain_neuro_from_ns"], 3_000_000_000)
            self.assertEqual(got["uncertain_through_ns"], 1_000_000_000)
            self.assertEqual([row["outcome"] for row in got["knots"]],
                             ["indeterminate", "indeterminate", "indeterminate", "neuro", "neuro"])
        got = open217_bounds(Fraction(844416, 1100000), Fraction(847242, 1100000),
                             Fraction(98, 100))
        self.assertEqual(got["target_time_bounds_ns"],
                         (Fraction(844416 * 8_623_248_998, 1100000) * Fraction(100, 98),
                          Fraction(847242 * 29_349_161_911, 1100000) * Fraction(100, 98)))

    def test_open217_display_rate(self):
        got = open217_bounds(Fraction(844416, 1976100), Fraction(847242, 1976100),
                             Fraction(98, 100))
        self.assertEqual(got["certain_neuro_from_ns"], 5_000_000_000)
        self.assertEqual(got["uncertain_through_ns"], 3_000_000_000)

    def test_other_ratio_can_make_srb_win(self):
        got = open217_bounds(Fraction(1, 100), Fraction(1, 100))
        self.assertIsNone(got["certain_neuro_from_ns"])
        self.assertIn("srb", [row["outcome"] for row in got["knots"]])
        with self.assertRaises(ValueError):
            open217_bounds(0, 1)


if __name__ == "__main__":
    unittest.main()
