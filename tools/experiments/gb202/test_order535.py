# SPDX-License-Identifier: MIT
import unittest

from order535 import compare_fixed


def row(order, rid, phase="measured", **overrides):
    value = dict(
        phase=phase, physical_order=order, rid=rid, cached_tokens=10,
        payload_digest="payload", recipe_digest="recipe", completion_tokens=192,
        input_tokens=371, admission_ns=5, ttfc_ns=20, full_ns=100,
        gaps=[1, 2, 3], error=None, completed=True,
    )
    value.update(overrides)
    return value


def series(order, arm, **overrides):
    return [row(order, f"{arm}-{index}", **overrides) for index in range(20)]


def context(order, phase):
    return [row(order, f"{phase}-control", phase=phase),
            row(order, f"{phase}-treatment", phase=phase)]


class Order535Test(unittest.TestCase):
    def test_fixed_c_c_with_context_and_both_rates(self):
        order = "C0_then_C1"
        result = compare_fixed(
            series(order, "control"), series(order, "treatment"), order=order,
            first=context(order, "first"), warmup=context(order, "warmup"))
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["physical_order"], order)
        self.assertEqual(result["samples_per_arm"], 20)
        self.assertEqual(result["control_samples_total"], 20)
        self.assertEqual(set(result["context"]), {"first", "warmup"})
        self.assertEqual(result["arms"]["control"]["median"]["full_tps"], 1.92e9)
        self.assertEqual(result["arms"]["control"]["median"]["after_first_tps"], 2.4e9)
        self.assertEqual(result["arms"]["control"]["cached_tokens"]["unique"], 1)
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])

    def test_fixed_obs_c_outlier_is_not_deleted(self):
        treatment = series("OBS_then_C", "treatment")
        treatment[19]["full_ns"] = 106
        result = compare_fixed(series("OBS_then_C", "control"), treatment)
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["paired"]["full_ns"]["max_ratio"], 1.06)
        self.assertFalse(result["quality"]["outliers_removed"])

    def test_after_first_and_full_rates_have_separate_limits(self):
        treatment = series("OBS_then_C", "treatment", ttfc_ns=50, full_ns=150)
        result = compare_fixed(series("OBS_then_C", "control"), treatment)
        self.assertIn("after_first_tps", result["quality"]["failed_metrics"])
        treatment = series("OBS_then_C", "treatment", full_ns=210)
        result = compare_fixed(series("OBS_then_C", "control"), treatment)
        self.assertIn("full_tps", result["quality"]["failed_metrics"])

    def test_gap_p95_and_worst_tail_are_not_smoothed_away(self):
        treatment = series("OBS_then_C", "treatment")
        treatment[0]["gaps"] = [1, 2, 3, 100]
        result = compare_fixed(series("OBS_then_C", "control"), treatment)
        self.assertEqual(result["arms"]["treatment"]["gaps"]["worst_ns"], 100)
        self.assertEqual(result["paired"]["gap_max_ns"]["max_ratio"], 100 / 3)
        self.assertEqual(result["paired"]["gap_p95_ns"]["max_ratio"], 100 / 3)
        self.assertNotIn("gap_max_ns", result["quality"]["failed_metrics"])
        self.assertTrue(result["quality"]["passed"])
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])

    def test_errors_and_first_warmup_failures_remain_visible(self):
        treatment = series("OBS_then_C", "treatment")
        treatment[0]["error"] = "synthetic"
        self.assertFalse(compare_fixed(series("OBS_then_C", "control"), treatment)["quality"]["passed"])
        first = context("OBS_then_C", "first")
        first[0]["error"] = "synthetic"
        result = compare_fixed(
            series("OBS_then_C", "control"), series("OBS_then_C", "treatment"), first=first)
        self.assertFalse(result["quality"]["passed"])
        self.assertEqual(result["quality"]["errors_or_incomplete"], 1)

    def test_cache_order_rid_and_missing_data_are_strict(self):
        control, treatment = series("OBS_then_C", "control"), series("OBS_then_C", "treatment")
        treatment[0]["cached_tokens"] = 11
        with self.assertRaises(ValueError):
            compare_fixed(control, treatment)
        control, treatment = series("OBS_then_C", "control"), series("OBS_then_C", "treatment")
        treatment[0]["rid"] = control[0]["rid"]
        with self.assertRaises(ValueError):
            compare_fixed(control, treatment)
        with self.assertRaises(ValueError):
            compare_fixed(series("AB", "control"), series("AB", "treatment"))
        with self.assertRaises(ValueError):
            compare_fixed(series("OBS_then_C", "control")[:19], treatment)
        treatment = series("OBS_then_C", "treatment", gaps=[])
        with self.assertRaises(ValueError):
            compare_fixed(control, treatment)

    def test_c_can_expand_to_forty_without_reselecting_primary_pairs(self):
        control, treatment = series("OBS_then_C", "control"), series("OBS_then_C", "treatment")
        extra = series("OBS_then_C", "extra")
        result = compare_fixed(control, treatment, extra_control=extra)
        self.assertEqual(result["control_samples_total"], 40)
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["extra_control"]["expanded_control"]["samples"], 40)
        self.assertEqual(result["paired"]["full_ns"]["median_ratio"], 1.0)
        extra[0]["error"] = "synthetic"
        result = compare_fixed(control, treatment, extra_control=extra)
        self.assertFalse(result["quality"]["passed"])
        self.assertIn("extra_control", result["quality"]["failed_metrics"])


if __name__ == "__main__":
    unittest.main()
