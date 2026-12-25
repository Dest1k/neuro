# SPDX-License-Identifier: MIT
import unittest

from cc548 import compare_control


def row(index, **overrides):
    value = dict(
        phase="measured", physical_order="C0_then_C1", rid=f"rid-{index}",
        cached_tokens=10, payload_digest="payload", recipe_digest="recipe",
        completion_tokens=192, input_tokens=371, admission_ns=5, ttfc_ns=20,
        full_ns=100, gaps=[1, 2, 3], error=None, completed=True,
    )
    value.update(overrides)
    return value


def series(**overrides):
    return [row(index, **overrides) for index in range(20)]


class CC548Test(unittest.TestCase):
    def test_identical_twenty_controls_pass_without_reordering(self):
        result = compare_control(series())
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["adjacent_pairs"], 10)
        self.assertEqual(result["drift_pairs"], 10)
        self.assertEqual(result["samples"], 20)
        self.assertEqual(result["arm"]["cached_tokens"]["unique"], 1)
        for section in ("adjacent", "drift"):
            for row in result[section].values():
                self.assertEqual(row["median_ratio"], 1.0)
        self.assertIn("10 adjacent", result["quality"]["power"])
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])

    def test_second_over_first_direction_and_rate_limit(self):
        rows = series()
        for index in range(1, 20, 2):
            rows[index]["full_ns"] = 110
        result = compare_control(rows)
        self.assertEqual(result["adjacent"]["full_ns"]["median_ratio"], 1.1)
        self.assertLess(result["adjacent"]["full_tps"]["median_ratio"], 0.97)
        self.assertIn("adjacent:full_ns", result["quality"]["failed_metrics"])
        self.assertIn("adjacent:full_tps", result["quality"]["failed_metrics"])

    def test_early_late_drift_is_separate_from_adjacent_pairs(self):
        rows = series()
        for index in range(10, 20):
            rows[index]["full_ns"] = 110
        result = compare_control(rows)
        self.assertEqual(result["adjacent"]["full_ns"]["median_ratio"], 1.0)
        self.assertEqual(result["drift"]["full_ns"]["median_ratio"], 1.1)
        self.assertIn("drift:full_ns", result["quality"]["failed_metrics"])
        self.assertNotIn("adjacent:full_ns", result["quality"]["failed_metrics"])

    def test_errors_incomplete_cache_and_count_are_strict(self):
        rows = series()
        rows[0]["error"] = "synthetic"
        self.assertFalse(compare_control(rows)["quality"]["passed"])
        rows = series()
        rows[0]["completed"] = False
        self.assertFalse(compare_control(rows)["quality"]["passed"])
        rows = series()
        rows[1]["cached_tokens"] = 11
        with self.assertRaises(ValueError):
            compare_control(rows)
        rows = series()
        rows[1]["rid"] = rows[0]["rid"]
        with self.assertRaises(ValueError):
            compare_control(rows)
        with self.assertRaises(ValueError):
            compare_control(series()[:19])

    def test_group_tail_is_reported_without_token_itl_or_filtering(self):
        rows = series()
        rows[1]["gaps"] = [1, 2, 3, 100]
        result = compare_control(rows)
        self.assertEqual(result["arm"]["gaps"]["worst_ns"], 100)
        self.assertEqual(result["adjacent"]["gap_max_ns"]["max_ratio"], 100 / 3)
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])


if __name__ == "__main__":
    unittest.main()
