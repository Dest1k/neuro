# SPDX-License-Identifier: MIT
import json
import unittest

from method523 import compare


def row(order, **overrides):
    value = dict(
        admission_ns=5, ttfc_ns=20, full_ns=100, delivered_tps=10.0,
        gaps=[1, 2, 3], error=None, completed=True, cached_tokens=10,
        order=order, recipe_digest="recipe", payload_digest="payload",
        completion_tokens=192,
    )
    value.update(overrides)
    return value


def series(**overrides):
    return [row("AB" if index % 2 == 0 else "BA", **overrides)
            for index in range(20)]


class Method523Test(unittest.TestCase):
    def test_c_c_identical_and_finite_output(self):
        result = compare(series(), series())
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["samples_per_arm"], 20)
        self.assertEqual(result["orders"], {"AB": 10, "BA": 10})
        self.assertEqual(result["arms"]["control"]["median"]["full_ns"], 100)
        self.assertEqual(result["arms"]["control"]["median"]["admission_ns"], 5)
        for row in result["paired"].values():
            self.assertEqual(row["median_ratio"], 1.0)
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])
        json.dumps(result, allow_nan=False)

    def test_scatter_and_uncomfortable_outlier_are_preserved(self):
        treatment = series()
        treatment[19]["full_ns"] = 106
        result = compare(series(), treatment)
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["paired"]["full_ns"]["max_ratio"], 1.06)
        self.assertEqual(result["arms"]["treatment"]["median"]["full_ns"], 100)
        self.assertFalse(result["quality"]["outliers_removed"])

    def test_gap_p95_and_admission_are_separate(self):
        treatment = series()
        treatment[0]["gaps"] = [1, 2, 3, 4]
        result = compare(series(), treatment)
        self.assertEqual(result["paired"]["gap_p95_ns"]["median_ratio"], 1.0)
        self.assertEqual(result["paired"]["gap_p95_ns"]["max_ratio"], 4 / 3)
        self.assertEqual(result["arms"]["treatment"]["gaps"]["worst_ns"], 4)
        self.assertEqual(result["arms"]["treatment"]["median"]["admission_ns"], 5)
        self.assertEqual(result["arms"]["treatment"]["median"]["ttfc_ns"], 20)
        self.assertEqual(result["arms"]["treatment"]["median"]["full_ns"], 100)
        self.assertFalse(result["quality"]["individual_itl"])

    def test_thresholds_and_errors_fail_without_filtering(self):
        treatment = series(full_ns=110)
        self.assertIn("full_ns", compare(series(), treatment)["quality"]["failed_metrics"])
        treatment = series(delivered_tps=9.6)
        self.assertIn("delivered_tps", compare(series(), treatment)["quality"]["failed_metrics"])
        treatment = series()
        treatment[0]["error"] = "synthetic"
        result = compare(series(), treatment)
        self.assertFalse(result["quality"]["passed"])
        self.assertEqual(result["quality"]["errors_or_incomplete"], 1)
        self.assertFalse(result["quality"]["outliers_removed"])
        treatment = series()
        treatment[1]["completed"] = False
        self.assertFalse(compare(series(), treatment)["quality"]["passed"])

    def test_mismatch_missing_data_and_unbalanced_order_rejected(self):
        treatment = series()
        treatment[0]["cached_tokens"] = 11
        with self.assertRaises(ValueError):
            compare(series(), treatment)
        treatment = series()
        treatment[0]["recipe_digest"] = "other"
        with self.assertRaises(ValueError):
            compare(series(), treatment)
        treatment = series()
        treatment[0]["full_ns"] = None
        with self.assertRaises(ValueError):
            compare(series(), treatment)
        with self.assertRaises(ValueError):
            compare(series(), series()[:19])
        control, treatment = series(), series()
        control[0]["order"] = treatment[0]["order"] = "BA"
        with self.assertRaises(ValueError):
            compare(control, treatment)
        treatment = series(gaps=[])
        with self.assertRaises(ValueError):
            compare(series(), treatment)


if __name__ == "__main__":
    unittest.main()
