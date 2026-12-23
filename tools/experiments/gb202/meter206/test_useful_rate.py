"""CPU edge tests for accepted-work accounting; no mining or network."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from useful_rate import (
    NS,
    choose,
    fixed_difficulty_rate,
    rate_bounds,
    required_count,
    wilson_count_bounds,
    work_rate,
)

DIFF = 2_097_152


class RateAccounting(unittest.TestCase):
    def test_observed_work_rate_uses_difficulty_sum_not_total_display(self):
        got = work_rate(180_355_072, 360_050_152_000)
        self.assertEqual(got, Fraction(180_355_072 * NS, 360_050_152_000))
        self.assertAlmostEqual(float(got), 500_916.53, places=2)
        longest = work_rate(14 * DIFF, 50_751_000_000)
        self.assertEqual(longest, Fraction(14 * DIFF * NS, 50_751_000_000))
        vardiff = work_rate(DIFF + 2 * DIFF, 30 * NS)
        self.assertEqual(vardiff, Fraction(DIFF, 10))

    def test_deterministic_bounds_cover_work_and_duration(self):
        got = rate_bounds(96, 100, 10 * NS, 20 * NS)
        self.assertEqual(got, (Fraction(24, 5), 10))
        self.assertEqual(rate_bounds(0, 0, 10 * NS, 20 * NS), (0, 0))
        for args in ((-1, 1, 1, 2), (2, 1, 1, 2), (0, 0, 0, 2), (0, 0, 2, 1)):
            with self.assertRaises(ValueError):
                rate_bounds(*args)

    def test_zero_and_positive_poisson_wilson_cases(self):
        zero = fixed_difficulty_rate(0, DIFF, 10 * NS)
        self.assertEqual(zero["observed"], 0)
        self.assertEqual(zero["model_bounds"][0], 0)
        self.assertAlmostEqual(zero["model_bounds"][1], 3.841458820694124 * DIFF / 10)
        observed = fixed_difficulty_rate(86, DIFF, 360 * NS)
        lo, hi = observed["model_bounds"]
        self.assertLess(lo, observed["observed"])
        self.assertGreater(hi, observed["observed"])
        self.assertEqual(observed["model"], "poisson-wilson-approximate")
        self.assertEqual(wilson_count_bounds(0), (0, wilson_count_bounds(0)[1]))

    def test_planning_count_is_only_a_model_threshold(self):
        self.assertEqual(required_count(0.5), 17)
        self.assertGreater(required_count(0.1), required_count(0.5))
        for target in (0.1, 0.5, 1.0):
            count = required_count(target)
            lo, hi = wilson_count_bounds(count)
            self.assertLessEqual((hi - lo) / (2 * count), target)
            if count > 1:
                lo, hi = wilson_count_bounds(count - 1)
                self.assertGreater((hi - lo) / (2 * (count - 1)), target)
        for value in (0, -1, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                required_count(value)

    def test_choice_requires_separated_bounds(self):
        self.assertEqual(choose((10, 12), (8, 9)), "candidate")
        self.assertEqual(choose((8, 9), (10, 12)), "baseline")
        self.assertEqual(choose((8, 10), (9, 12)), "indeterminate")
        self.assertEqual(choose((0, 1), (0, 1)), "indeterminate")
        with self.assertRaises(ValueError):
            choose((float("nan"), 1), (0, 1))
        with self.assertRaises(ValueError):
            choose((True, 1), (0, 1))

    def test_invalid_observations_fail_closed(self):
        for count in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                fixed_difficulty_rate(count, DIFF, 10 * NS)
        for difficulty in (0, -1, True):
            with self.assertRaises(ValueError):
                fixed_difficulty_rate(1, difficulty, 10 * NS)
        for confidence in (0, 1, True, float("nan")):
            with self.assertRaises(ValueError):
                fixed_difficulty_rate(1, DIFF, 10 * NS, confidence)


if __name__ == "__main__":
    unittest.main()
