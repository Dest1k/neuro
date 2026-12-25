# SPDX-License-Identifier: MIT
import unittest

from control618 import CACHED_TOKENS, ORDER, SETTLE_NS, compare_blocks


def row(index, phase="measured", cached_tokens=CACHED_TOKENS):
    return {
        "phase": phase,
        "physical_order": ORDER,
        "rid": f"fixture-rid-{index}",
        "sequence": index,
        "load_id": "fixture-load",
        "settle_ns": None if index == 0 else SETTLE_NS,
        "cached_tokens": cached_tokens,
        "payload_digest": "fixture-payload",
        "recipe_digest": "fixture-recipe",
        "completion_tokens": 192,
        "input_tokens": 371,
        "admission_ns": 5,
        "ttfc_ns": 20,
        "full_ns": 100,
        "gaps": [1, 2, 3],
        "error": None,
        "completed": True,
    }


def fixture():
    first = row(0, "first", 0)
    warmup = row(1, "warmup")
    block0 = [row(index) for index in range(2, 22)]
    block1 = [row(index) for index in range(22, 42)]
    return first, warmup, block0, block1


class Control618Tests(unittest.TestCase):
    def compare(self, change=None):
        data = fixture()
        if change:
            change(data)
        return compare_blocks(*data)

    def reject(self, change, reason):
        with self.assertRaisesRegex(ValueError, reason):
            self.compare(change)

    def test_one_load_and_two_complete_blocks_pass(self):
        result = self.compare()
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["request_total"], 42)
        self.assertEqual(result["samples_per_block"], 20)
        self.assertEqual(result["context"]["first"]["cached_tokens"]["max"], 0)
        self.assertEqual(result["context"]["warmup"]["cached_tokens"]["min"], 256)
        self.assertEqual(result["block_comparison"]["arms"]["treatment"]["cached_tokens"]["unique"], 1)
        self.assertEqual(result["block_comparison"]["paired"]["full_ns"]["median_ratio"], 1.0)
        self.assertEqual(result["within_blocks"]["C0"]["adjacent_pairs"], 10)
        self.assertEqual(result["within_blocks"]["C1"]["drift_pairs"], 10)
        self.assertEqual(result["settling_gap"]["min_ns"], 1_350_000_000)
        self.assertFalse(result["quality"]["outliers_removed"])

    def test_existing_timing_and_rate_boundaries_are_unchanged(self):
        for admission, passed in ((5.25, True), (5.250001, False)):
            with self.subTest(admission=admission):
                def change(data):
                    for row in data[3]:
                        row["admission_ns"] = admission
                result = self.compare(change)
                self.assertAlmostEqual(
                    result["block_comparison"]["paired"]["admission_ns"]["median_ratio"],
                    admission / 5)
                self.assertEqual("blocks:admission_ns" not in result["quality"]["failed_metrics"], passed)
        for rate_ratio, passed in ((0.97, True), (0.9699, False)):
            with self.subTest(rate_ratio=rate_ratio):
                def change(data):
                    for row in data[3]:
                        row["full_ns"] = 100 / rate_ratio
                        row["ttfc_ns"] = row["full_ns"] - 80
                result = self.compare(change)
                self.assertAlmostEqual(
                    result["block_comparison"]["paired"]["full_tps"]["median_ratio"], rate_ratio)
                self.assertEqual("blocks:full_tps" not in result["quality"]["failed_metrics"], passed)

    def test_cold_start_cache_and_context_errors_stay_visible(self):
        self.reject(lambda data: data[0].update(cached_tokens=256), "cold first")
        self.reject(lambda data: data[1].update(cached_tokens=0), "actual cached")
        self.reject(lambda data: data[2][0].update(cached_tokens=255), "actual cached")
        result = self.compare(lambda data: data[0].update(error="synthetic-first"))
        self.assertFalse(result["quality"]["passed"])
        self.assertIn("context_errors", result["quality"]["failed_metrics"])
        self.assertEqual(result["quality"]["errors_or_incomplete"], 1)
        self.assertEqual(result["context"]["first"]["errors"], 1)
        result = self.compare(lambda data: data[3][19].update(completed=False))
        self.assertFalse(result["quality"]["passed"])
        self.assertEqual(result["quality"]["errors_or_incomplete"], 1)
        self.assertEqual(result["block_comparison"]["arms"]["treatment"]["incomplete"], 1)

    def test_sequence_load_gap_rid_and_count_are_strict(self):
        self.reject(lambda data: data[3][0].update(load_id="new-load"), "one C load")
        self.reject(lambda data: data[3][0].update(sequence=99), "sequence")
        self.reject(lambda data: data[3][0].update(sequence=True), "sequence")
        self.reject(lambda data: data[2][0].update(settle_ns=SETTLE_NS - 1), "settling gap")
        self.reject(lambda data: data[0].update(settle_ns=SETTLE_NS), "first settling gap")
        self.reject(lambda data: data[1].update(rid=data[0]["rid"]), "unique RID")
        self.reject(lambda data: data[2].pop(), "20 measurements")
        self.reject(lambda data: data[2][0].update(payload_digest="other"), "payload_digest")

    def test_within_block_diagnostics_and_extrema_are_not_smoothed(self):
        def adjacent(data):
            for row in data[2][1::2]:
                row["gaps"] = [1, 2, 3, 100]
        result = self.compare(adjacent)
        self.assertIn("C0:adjacent:gap_max_ns", result["quality"]["failed_metrics"])
        self.assertEqual(result["within_blocks"]["C0"]["arm"]["gaps"]["worst_ns"], 100)
        self.assertFalse(result["quality"]["outliers_removed"])

        def drift(data):
            for row in data[3][10:]:
                row["full_ns"] = 110
        result = self.compare(drift)
        self.assertIn("C1:drift:full_ns", result["quality"]["failed_metrics"])
        self.assertEqual(result["within_blocks"]["C1"]["drift"]["full_ns"]["median_ratio"], 1.1)

    def test_fixed_order_does_not_create_obs_causal_claim(self):
        result = self.compare()
        self.assertEqual(result["physical_order"], "C0_then_C1")
        self.assertIn("not established", result["quality"]["causal_attribution"])
        self.assertIn("confounded", result["quality"]["fixed_order_limit"])
        self.assertFalse(result["quality"]["individual_itl"])
        result = self.compare(lambda data: data[2][0].update(error="synthetic"))
        self.assertIn("blocked", result["quality"]["causal_attribution"])


if __name__ == "__main__":
    unittest.main()
