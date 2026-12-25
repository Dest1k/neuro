# SPDX-License-Identifier: MIT
from hashlib import sha256
import json
import unittest

import cc548
from anchor630 import ORDER, analyze, analyze_anchor, analyze_bytes


def row(arm, position):
    return {
        "arm": arm,
        "rid": f"{arm}-{position}",
        "position": position,
        "physical_order": ORDER,
        "phase": "measured",
        "cached_tokens": 256,
        "payload_digest": "fixture-payload",
        "recipe_digest": "fixture-recipe",
        "completion_tokens": 192,
        "input_tokens": 371,
        "admission_ns": 5,
        "ttfc_ns": 20,
        "full_ns": 100,
        "gaps": [1, 2],
        "completed": True,
        "error": None,
    }


def fixture():
    return {
        "schema": "export544.v1",
        "physical_order": ORDER,
        "analysis_ready": True,
        "outliers_removed": False,
        "individual_itl": False,
        "causal_attribution": False,
        "control": [row("C", position) for position in range(2, 22)],
        "treatment": [row("OBS", position) for position in range(2, 22)],
    }


class Anchor630Tests(unittest.TestCase):
    def analyze(self, change=None):
        exported = fixture()
        if change:
            change(exported)
        return analyze(exported)

    def test_anchor_all_nineteen_and_separate_nonoverlap(self):
        result = self.analyze()
        for arm in ("C", "OBS"):
            row = result["arms"][arm]
            self.assertEqual(row["anchor_2_to_3"]["from"], 2)
            self.assertEqual(row["anchor_2_to_3"]["to"], 3)
            adjacent = row["adjacent"]
            self.assertEqual(adjacent["pair_count"], 19)
            self.assertEqual([(p["from"], p["to"]) for p in adjacent["pairs"]],
                             [(i, i + 1) for i in range(2, 21)])
            self.assertFalse(adjacent["independent_pairs_claimed"])
            nonoverlap = row["nonoverlapping"]
            self.assertEqual(nonoverlap["pair_count"], 10)
            self.assertEqual([(p["from"], p["to"]) for p in nonoverlap["pairs"]],
                             [(i, i + 1) for i in range(2, 22, 2)])
            self.assertFalse(nonoverlap["independent_pairs_claimed"])
            self.assertEqual(adjacent["paired"]["full_ns"]["median_ratio"], 1.0)
        exported = fixture()
        reference = cc548.compare_control(exported["control"])
        self.assertEqual(result["arms"]["C"]["nonoverlapping"]["paired"], reference["adjacent"])

    def test_anchor_direction_and_arm_separation(self):
        def change(exported):
            exported["treatment"][1]["full_ns"] = 110
        result = self.analyze(change)
        self.assertEqual(result["arms"]["C"]["anchor_2_to_3"]["ratios"]["full_ns"], 1.0)
        obs = result["arms"]["OBS"]
        self.assertEqual(obs["anchor_2_to_3"]["ratios"]["full_ns"], 1.1)
        self.assertIn("full_ns", obs["anchor_2_to_3"]["failed_metrics"])
        self.assertIn("full_tps", obs["anchor_2_to_3"]["failed_metrics"])
        self.assertEqual(obs["adjacent"]["pairs"][0]["ratios"]["full_ns"], 1.1)
        self.assertAlmostEqual(obs["adjacent"]["pairs"][1]["ratios"]["full_ns"], 1 / 1.1)
        self.assertEqual(obs["adjacent"]["paired"]["full_ns"]["median_ratio"], 1.0)
        self.assertEqual(obs["nonoverlapping"]["pairs"][0]["ratios"]["full_ns"], 1.1)
        self.assertFalse(result["interpretation"]["outliers_removed"])

    def test_exact_existing_thresholds_on_single_anchor(self):
        for value, failed in ((5.25, False), (5.250001, True)):
            with self.subTest(admission=value):
                result = self.analyze(lambda e: e["control"][1].update(admission_ns=value))
                anchor = result["arms"]["C"]["anchor_2_to_3"]
                self.assertAlmostEqual(anchor["ratios"]["admission_ns"], value / 5)
                self.assertEqual("admission_ns" in anchor["failed_metrics"], failed)
        for ratio, failed in ((0.97, False), (0.9699, True)):
            with self.subTest(rate_ratio=ratio):
                def change(exported):
                    row = exported["control"][1]
                    row["full_ns"] = 100 / ratio
                    row["ttfc_ns"] = row["full_ns"] - 80
                anchor = self.analyze(change)["arms"]["C"]["anchor_2_to_3"]
                self.assertAlmostEqual(anchor["ratios"]["full_tps"], ratio)
                self.assertEqual("full_tps" in anchor["failed_metrics"], failed)

    def test_cache_error_and_incomplete_remain_visible(self):
        with self.assertRaisesRegex(ValueError, "cached_tokens"):
            self.analyze(lambda e: e["control"][1].update(cached_tokens=255))
        result = self.analyze(lambda e: e["control"][1].update(error="synthetic"))
        arm = result["arms"]["C"]
        self.assertEqual(arm["errors_or_incomplete"], 1)
        self.assertIn("errors", arm["anchor_2_to_3"]["failed_metrics"])
        self.assertIn("errors", arm["adjacent"]["failed_metrics"])
        result = self.analyze(lambda e: e["treatment"][-1].update(completed=False))
        self.assertEqual(result["arms"]["OBS"]["errors_or_incomplete"], 1)
        self.assertIn("errors", result["arms"]["OBS"]["nonoverlapping"]["failed_metrics"])

    def test_wrong_shape_order_or_positions_are_rejected(self):
        for change, reason in (
                (lambda e: e.update(analysis_ready=False), "analysis ready"),
                (lambda e: e.update(outliers_removed=True), "analysis ready"),
                (lambda e: e.update(physical_order="C0_then_C1"), "OBS_then_C"),
                (lambda e: e.update(control=e["control"][:19]), "20"),
                (lambda e: e["control"][1].update(position=4), "contiguous"),
                (lambda e: e["control"][1].update(rid=e["control"][0]["rid"]), "duplicate")):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    self.analyze(change)

    def test_partial_new_run_uses_only_the_real_anchor_pair(self):
        exported = fixture()
        exported["control"][1]["full_ns"] = 110
        result = analyze_anchor(exported["control"][0], exported["control"][1])
        self.assertEqual(result["pair"]["ratios"]["full_ns"], 1.1)
        self.assertNotIn("adjacent", result)
        self.assertTrue(result["interpretation"]["single_sequential_pair"])
        self.assertFalse(result["interpretation"]["independent_replication"])
        with self.assertRaisesRegex(ValueError, "positions 2 and 3"):
            analyze_anchor(exported["control"][1], exported["control"][2])

    def test_byte_level_source_binding(self):
        raw = json.dumps(fixture(), separators=(",", ":")).encode()
        result = analyze_bytes(raw)
        self.assertEqual(result["source"]["sha256"], sha256(raw).hexdigest())
        self.assertEqual(result["source"]["schema"], "export544.v1")
        self.assertEqual(result["arms"]["C"]["adjacent"]["pair_count"], 19)

    def test_output_has_no_request_aliases_or_causal_claim(self):
        result = self.analyze()
        rendered = repr(result)
        self.assertNotIn("C-2", rendered)
        self.assertNotIn("OBS-3", rendered)
        self.assertFalse(result["interpretation"]["causal_attribution"])
        self.assertFalse(result["interpretation"]["individual_itl"])
        self.assertFalse(result["interpretation"]["nonoverlap_proves_independence"])


if __name__ == "__main__":
    unittest.main()
