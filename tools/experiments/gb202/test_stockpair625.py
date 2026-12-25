# SPDX-License-Identifier: MIT
import unittest

from control618 import SETTLE_NS
from stockpair625 import ORDER, SCHEMA, adapt, compare_export


def row(position):
    phase = "first" if position == 0 else "warmup" if position == 1 else "measured"
    cached = 0 if position == 0 else 256
    value = {
        "arm": "C",
        "rid": f"C-{position:02d}",
        "position": position,
        "physical_order": ORDER,
        "phase": phase,
        "payload_digest": "fixture-profile",
        "recipe_digest": "fixture-recipe",
        "input_tokens": 371,
        "completion_tokens": 192,
        "cached_tokens": cached,
        "cache_hit": cached > 0,
        "admission_ns": 5,
        "ttfc_ns": 20,
        "full_ns": 100,
        "gaps": [1, 2],
        "gap_p95_ns": 2,
        "gap_max_ns": 2,
        "groups": 3,
        "first_group_tokens": 1,
        "usage_samples": [[0, 0], [20, 1], [50, 7], [90, 192]],
        "full_tps": 1.92e9,
        "after_first_tps": 2.4e9,
        "completed": True,
        "error": None,
    }
    if position:
        value.update(pause_ns=SETTLE_NS, prior_settled_to_start_ns=SETTLE_NS,
                     prior_eof_to_start_ns=SETTLE_NS + 1)
    return value


def fixture():
    return {
        "schema": SCHEMA,
        "physical_order": ORDER,
        "load_id": "fixture-load-alias",
        "one_load_verified": True,
        "measured_per_block": 20,
        "analysis_ready": True,
        "warmed": True,
        "mismatch_positions": [],
        "uncovered_positions": [],
        "outliers_removed": False,
        "individual_itl": False,
        "causal_attribution": False,
        "first": [row(0)],
        "warmup": [row(1)],
        "control": [row(position) for position in range(2, 22)],
        "treatment": [row(position) for position in range(22, 42)],
    }


class StockPair625Tests(unittest.TestCase):
    def compare(self, change=None):
        exported = fixture()
        if change:
            change(exported)
        return compare_export(exported)

    def reject(self, change, reason):
        with self.assertRaisesRegex(ValueError, reason):
            self.compare(change)

    def test_future_forty_two_rows_adapt_to_control618(self):
        exported = fixture()
        first, warmup, block0, block1 = adapt(exported)
        self.assertEqual(first["settle_ns"], None)
        self.assertEqual(warmup["settle_ns"], SETTLE_NS)
        self.assertEqual(first["sequence"], 0)
        self.assertEqual(block0[0]["sequence"], 2)
        self.assertEqual(block1[-1]["sequence"], 41)
        self.assertEqual(exported["control"][0]["position"], 2)
        self.assertNotIn("sequence", exported["control"][0])
        result = compare_export(exported)
        self.assertTrue(result["quality"]["passed"])
        self.assertEqual(result["request_total"], 42)
        self.assertEqual(result["stockpair625"]["rows_adapted"], 42)
        self.assertFalse(result["stockpair625"]["current_l611_twenty_relabelled_as_two_blocks"])

    def test_existing_obs_c_export_cannot_become_c_c(self):
        self.reject(lambda e: e.update(schema="export544.v1"), "schema")
        self.reject(lambda e: e.update(physical_order="OBS_then_C"), "C0_then_C1")
        self.reject(lambda e: e["treatment"][0].update(arm="OBS"), "C-only")
        self.reject(lambda e: e.update(control=e["control"][:19]), "20 rows")
        self.reject(lambda e: e.update(analysis_ready=False), "incomplete")
        self.reject(lambda e: e.update(mismatch_positions=[4]), "unmatched")
        self.reject(lambda e: e.update(uncovered_positions=[3]), "incomplete")

    def test_one_load_and_contiguous_positions_are_mandatory(self):
        self.reject(lambda e: e.update(one_load_verified=False), "one verified")
        self.reject(lambda e: e.update(load_id=""), "load_id")
        self.reject(lambda e: e["control"][0].update(load_id="other"), "one C load")
        self.reject(lambda e: e["control"][0].update(position=3), "position")
        self.reject(lambda e: e["control"][0].update(position=True), "position")
        self.reject(lambda e: e["warmup"].append(row(1)), "one C warmup")

    def test_settle_boundaries_and_first_are_strict(self):
        self.reject(lambda e: e["control"][0].update(
            prior_settled_to_start_ns=SETTLE_NS - 1), "settling")
        self.reject(lambda e: e["control"][0].update(pause_ns=SETTLE_NS + 1),
                    "settling boundaries")
        self.reject(lambda e: e["control"][0].update(
            prior_eof_to_start_ns=SETTLE_NS), "settling boundaries")
        self.reject(lambda e: e["control"][0].pop("pause_ns"), "spacing")
        self.reject(lambda e: e["first"][0].update(prior_settled_to_start_ns=SETTLE_NS),
                    "first request")

    def test_actual_cache_and_context_errors_are_preserved(self):
        self.reject(lambda e: e["first"][0].update(cached_tokens=256, cache_hit=True),
                    "cold first")
        self.reject(lambda e: e["warmup"][0].update(cached_tokens=0, cache_hit=False),
                    "actual cached")
        self.reject(lambda e: e["control"][0].update(cached_tokens=255, cache_hit=True),
                    "actual cached")
        result = self.compare(lambda e: e["first"][0].update(error="synthetic"))
        self.assertFalse(result["quality"]["passed"])
        self.assertIn("context_errors", result["quality"]["failed_metrics"])
        result = self.compare(lambda e: e["treatment"][0].update(completed=False))
        self.assertFalse(result["quality"]["passed"])
        self.assertEqual(result["quality"]["errors_or_incomplete"], 1)

    def test_exported_derived_fields_must_match_original_client_rows(self):
        self.reject(lambda e: e["control"][0].update(gap_p95_ns=1), "derived field")
        self.reject(lambda e: e["control"][0].update(full_tps=1), "derived field")
        self.reject(lambda e: e["control"][0].update(cache_hit=False), "cache_hit")
        self.reject(lambda e: e["control"][0].update(groups=99), "group count")
        self.reject(lambda e: e.update(measured_per_block=19), "20 measurements")

    def test_analysis_flags_cannot_claim_filtering_or_causality(self):
        for field in ("outliers_removed", "individual_itl", "causal_attribution"):
            with self.subTest(field=field):
                self.reject(lambda e, f=field: e.update({f: True}), "analysis flags")
        result = self.compare()
        self.assertFalse(result["quality"]["outliers_removed"])
        self.assertFalse(result["quality"]["individual_itl"])
        self.assertIn("not established", result["quality"]["causal_attribution"])


if __name__ == "__main__":
    unittest.main()
