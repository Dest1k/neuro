# SPDX-License-Identifier: MIT
from hashlib import sha256
import json
from statistics import median
import unittest

from baseline632 import analyze, analyze_bytes


def published_pair(control, observed):
    deltas = [o - c for c, o in zip(control, observed)]
    return {
        "median_delta_ns": median(deltas),
        "mean_delta_ns": sum(deltas) / 20,
        "sum_delta_ns": sum(deltas),
        "median_ratio": median(o / c for c, o in zip(control, observed)),
        "longer": sum(delta > 0 for delta in deltas),
    }


def admission_fixture():
    values = {
        "continue_ns": (10, 10),
        "interim_to_intent_ns": (40, 50),
        "intent_to_body_ns": (30, 30),
        "send_ns": (20, 20),
        "permission_ns": (70, 80),
        "admission_ns": (100, 110),
    }
    return {"data": {"paired": {
        key: published_pair([c] * 20, [o] * 20) for key, (c, o) in values.items()
    }}}


def row(arm, position):
    observed = arm == "OBS"
    gaps = [60, 120, 70] if observed else [50, 100, 50]
    admission = 110 if observed else 100
    full = 550 if observed else 500
    return {
        "arm": arm,
        "rid": f"{arm}-{position}",
        "position": position,
        "physical_order": "OBS_then_C",
        "phase": "measured",
        "cached_tokens": 256,
        "payload_digest": "fixture-payload",
        "recipe_digest": "fixture-recipe",
        "completion_tokens": 192,
        "input_tokens": 371,
        "admission_ns": admission,
        "continue_ns": 10,
        "permission_ns": 80 if observed else 70,
        "send_ns": 20,
        "ttfc_ns": 20,
        "full_ns": full,
        "total_ns": full,
        "total_from_start_ns": admission + full,
        "generation_ns": sum(gaps),
        "gaps": gaps,
        "completed": True,
        "error": None,
    }


def fixture():
    return {
        "schema": "export544.v1",
        "physical_order": "OBS_then_C",
        "analysis_ready": True,
        "outliers_removed": False,
        "individual_itl": False,
        "causal_attribution": False,
        "control": [row("C", position) for position in range(2, 22)],
        "treatment": [row("OBS", position) for position in range(2, 22)],
    }


class Baseline632Tests(unittest.TestCase):
    def analyze(self, change=None, admission_change=None):
        exported, admission = fixture(), admission_fixture()
        if change:
            change(exported)
        if admission_change:
            admission_change(admission)
        return analyze(exported, admission)

    def test_paired_visible_and_duration_identities(self):
        result = self.analyze()
        self.assertEqual(result["pairs"], 20)
        pair = result["visible_pairs"][0]
        expected = {
            "first_gap_ns": 10,
            "later_gaps_ns": 40,
            "visible_generation_ns": 50,
            "other_full_ns": 0,
            "full_ns": 50,
            "worst_gap_ns": 20,
            "worst_without_first_ns": 20,
            "admission_ns": 10,
            "total_from_start_ns": 60,
            "first_to_worst_effect_ns": 0,
        }
        self.assertEqual(pair["delta_ns"], expected)
        self.assertEqual(pair["first_max_category"], "neither")
        summary = result["visible_summary"]
        self.assertTrue(summary["sum_identities_hold"])
        self.assertEqual(summary["paired"]["visible_generation_ns"]["sum_delta_ns"], 1000)
        self.assertEqual(summary["paired"]["full_ns"]["sum_delta_ns"], 1000)
        self.assertEqual(summary["paired"]["total_from_start_ns"]["sum_delta_ns"], 1200)
        self.assertEqual(summary["first_to_worst_effect"]["median_delta_ns"], 0)
        self.assertTrue(summary["first_to_worst_is_arithmetic_not_causal"])
        self.assertTrue(result["interpretation"]["paired_deltas_before_medians"])
        self.assertIsNone(result["interpretation"]["fixed_order_logger_cost"])

    def test_first_max_categories_and_nonlinear_worst(self):
        def change(exported):
            for row in exported["control"]:
                row["gaps"] = [100, 50, 50]
            for row in exported["treatment"]:
                row["gaps"] = [120, 60, 70]
        result = self.analyze(change)
        pair = result["visible_pairs"][0]
        self.assertEqual(pair["first_max_category"], "both")
        self.assertEqual(pair["delta_ns"]["worst_gap_ns"], 20)
        self.assertEqual(pair["delta_ns"]["worst_without_first_ns"], 20)
        self.assertEqual(pair["delta_ns"]["first_to_worst_effect_ns"], 0)
        self.assertEqual(result["visible_summary"]["first_max_categories"]["both"], 20)
        self.assertEqual(result["visible_summary"]["first_to_worst_effect"]["sum_delta_ns"], 0)

        result = self.analyze(lambda e: [row.update(gaps=[120, 60, 70])
                                         for row in e["treatment"]])
        pair = result["visible_pairs"][0]
        self.assertEqual(pair["first_max_category"], "OBS_only")
        self.assertEqual(pair["delta_ns"]["worst_gap_ns"], 20)
        self.assertEqual(pair["delta_ns"]["worst_without_first_ns"], -30)
        self.assertEqual(pair["delta_ns"]["first_to_worst_effect_ns"], 50)
        self.assertEqual(result["visible_summary"]["first_max_categories"]["OBS_only"], 20)

    def test_drift_is_separate_for_c_and_obs(self):
        result = self.analyze()
        for arm in ("C", "OBS"):
            self.assertEqual(result["drift"][arm]["pair_count"], 10)
            self.assertEqual(result["drift"][arm]["failed_metrics"], [])
            self.assertEqual(result["drift"][arm]["paired"]["full_ns"]["median_ratio"], 1.0)
        result = self.analyze(lambda e: [row.update(ttfc_ns=22)
                                         for row in e["control"][10:]])
        self.assertIn("drift:ttfc_ns", result["drift"]["C"]["failed_metrics"])
        self.assertEqual(result["drift"]["OBS"]["failed_metrics"], [])
        result = self.analyze(lambda e: [row.update(ttfc_ns=22)
                                         for row in e["treatment"][10:]])
        self.assertEqual(result["drift"]["C"]["failed_metrics"], [])
        self.assertIn("drift:ttfc_ns", result["drift"]["OBS"]["failed_metrics"])

    def test_admission_binding_and_sum_not_median_addition(self):
        result = self.analyze()
        admission = result["admission"]
        self.assertTrue(admission["sum_delta_identity"])
        self.assertFalse(admission["component_medians_additive"])
        self.assertTrue(admission["permission_is_overlapping_subtotal"])
        self.assertEqual(admission["paired"]["admission_ns"]["sum_delta_ns"], 200)
        self.assertEqual(admission["paired"]["interim_to_intent_ns"]["sum_delta_ns"], 200)
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.analyze(admission_change=lambda a: a["data"]["paired"]["continue_ns"].update(
                sum_delta_ns=1))
        with self.assertRaisesRegex(ValueError, "component sum"):
            self.analyze(admission_change=lambda a: a["data"]["paired"]["interim_to_intent_ns"].update(
                sum_delta_ns=201))

    def test_mismatch_loss_and_invalid_duration_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "cached_tokens"):
            self.analyze(lambda e: e["control"][0].update(cached_tokens=255))
        with self.assertRaisesRegex(ValueError, "generation mismatch"):
            self.analyze(lambda e: e["control"][0].update(generation_ns=201))
        with self.assertRaisesRegex(ValueError, "admission/full/total"):
            self.analyze(lambda e: e["control"][0].update(total_from_start_ns=601))
        with self.assertRaisesRegex(ValueError, "analysis-ready"):
            self.analyze(lambda e: e.update(analysis_ready=False))
        result = self.analyze(lambda e: e["control"][0].update(error="synthetic"))
        self.assertEqual(result["drift"]["C"]["errors_or_incomplete"], 1)

    def test_source_binding_and_no_request_aliases(self):
        export_raw = json.dumps(fixture(), separators=(",", ":")).encode()
        admission_raw = json.dumps(admission_fixture(), separators=(",", ":")).encode()
        result = analyze_bytes(export_raw, admission_raw)
        self.assertEqual(result["sources"]["export544"]["sha256"], sha256(export_raw).hexdigest())
        self.assertEqual(result["sources"]["admission617"]["sha256"], sha256(admission_raw).hexdigest())
        rendered = repr(result)
        self.assertNotIn("C-2", rendered)
        self.assertNotIn("OBS-3", rendered)
        self.assertFalse(result["interpretation"]["outliers_removed"])
        self.assertFalse(result["interpretation"]["individual_itl"])


if __name__ == "__main__":
    unittest.main()
