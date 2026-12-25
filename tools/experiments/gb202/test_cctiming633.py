# SPDX-License-Identifier: MIT
from copy import deepcopy
import unittest

from cctiming633 import attach
from control618 import SETTLE_NS
from stockpair625 import adapt, compare_export

FIELDS = ("interim_to_intent_ns", "intent_to_body_ns")


def row(arm, position, order):
    offset = 10 if arm == "OBS" else 0
    permission = 3 + offset
    cached = 0 if position == 0 else 256
    value = {
        "arm": arm,
        "rid": f"{arm}-{position}",
        "position": position,
        "physical_order": order,
        "phase": "first" if position == 0 else "warmup" if position == 1 else "measured",
        "cached_tokens": cached,
        "cache_hit": cached > 0,
        "payload_digest": "fixture-payload",
        "recipe_digest": "fixture-recipe",
        "completion_tokens": 192,
        "input_tokens": 371,
        "continue_ns": 1,
        "permission_ns": permission,
        "send_ns": 1,
        "admission_ns": permission + 2,
        "ttfc_ns": 20,
        "full_ns": 100,
        "gaps": [1, 2],
        "gap_p95_ns": 2,
        "gap_max_ns": 2,
        "groups": 3,
        "full_tps": 1.92e9,
        "after_first_tps": 2.4e9,
        "completed": True,
        "error": None,
    }
    if position:
        value.update(pause_ns=SETTLE_NS, prior_settled_to_start_ns=SETTLE_NS,
                     prior_eof_to_start_ns=SETTLE_NS + 1)
    return value


def admission_row(arm, position):
    exported = row(arm, position, "OBS_then_C")
    return {
        "position": position,
        **{key: exported[key] for key in
           ("continue_ns", "permission_ns", "send_ns", "admission_ns")},
        "interim_to_intent_ns": 1,
        "intent_to_body_ns": 2 + (10 if arm == "OBS" else 0),
    }


def original_export():
    order = "OBS_then_C"
    return {
        "schema": "export544.v1",
        "physical_order": order,
        "analysis_ready": True,
        "outliers_removed": False,
        "individual_itl": False,
        "causal_attribution": False,
        "first": [row("C", 0, order), row("OBS", 0, order)],
        "warmup": [row("C", 1, order), row("OBS", 1, order)],
        "control": [row("C", p, order) for p in range(2, 22)],
        "treatment": [row("OBS", p, order) for p in range(2, 22)],
    }


def original_admission():
    return {
        "schema": "admission617.v1",
        "physical_order": "OBS_then_C",
        "measured_per_arm": 20,
        "rows": {arm: [admission_row(arm, p) for p in range(22)]
                 for arm in ("C", "OBS")},
    }


def cc_export():
    order = "C0_then_C1"
    return {
        "schema": "export544.c-c.v1",
        "physical_order": order,
        "load_id": "fixture-load",
        "one_load_verified": True,
        "measured_per_block": 20,
        "analysis_ready": True,
        "warmed": True,
        "mismatch_positions": [],
        "uncovered_positions": [],
        "outliers_removed": False,
        "individual_itl": False,
        "causal_attribution": False,
        "first": [row("C", 0, order)],
        "warmup": [row("C", 1, order)],
        "control": [row("C", p, order) for p in range(2, 22)],
        "treatment": [row("C", p, order) for p in range(22, 42)],
    }


def cc_admission():
    return {
        "schema": "admission617.c-c.v1",
        "physical_order": "C0_then_C1",
        "measured_per_block": 20,
        "one_load_verified": True,
        "load_id": "fixture-load",
        "rows": {"C": [admission_row("C", p) for p in range(42)]},
    }


class CCTiming633Tests(unittest.TestCase):
    def test_original_admission617_rows_attach_by_role_and_position(self):
        exported = original_export()
        before = deepcopy(exported)
        result = attach(exported, original_admission())
        self.assertEqual(exported, before)
        self.assertEqual(result["cctiming633"]["rows_attached"], 44)
        for field in ("first", "warmup", "control", "treatment"):
            for row in result[field]:
                source = admission_row(row["arm"], row["position"])
                self.assertEqual({key: row[key] for key in FIELDS},
                                 {key: source[key] for key in FIELDS})
        self.assertEqual(result["control"][0]["interim_to_intent_ns"], 1)
        self.assertEqual(result["treatment"][0]["intent_to_body_ns"], 12)
        self.assertFalse(result["cctiming633"]["raw_timestamps_exported"])
        self.assertFalse(result["cctiming633"]["hot_path_changed"])

    def test_future_c_c_rows_pass_real_stockpair625(self):
        result = attach(cc_export(), cc_admission())
        self.assertEqual(result["cctiming633"]["rows_attached"], 42)
        first, warmup, block0, block1 = adapt(result)
        for adapted in (first, warmup, *block0, *block1):
            source = admission_row("C", adapted["position"])
            self.assertEqual({key: adapted[key] for key in FIELDS},
                             {key: source[key] for key in FIELDS})
        comparison = compare_export(result)
        self.assertTrue(comparison["quality"]["passed"])
        self.assertEqual(comparison["request_total"], 42)

    def test_shuffled_missing_and_wrong_rows_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "position offset"):
            exported = original_export()
            exported["control"].reverse()
            attach(exported, original_admission())
        with self.assertRaisesRegex(ValueError, "role mismatch"):
            exported = original_export()
            exported["first"].reverse()
            attach(exported, original_admission())
        with self.assertRaisesRegex(ValueError, "position offset"):
            admission = original_admission()
            admission["rows"]["C"].reverse()
            attach(original_export(), admission)
        with self.assertRaisesRegex(ValueError, "timing field"):
            admission = original_admission()
            del admission["rows"]["C"][2]["interim_to_intent_ns"]
            attach(original_export(), admission)
        with self.assertRaisesRegex(ValueError, "permission"):
            admission = original_admission()
            admission["rows"]["C"][2]["intent_to_body_ns"] += 1
            attach(original_export(), admission)
        with self.assertRaisesRegex(ValueError, "duration changed"):
            exported = original_export()
            exported["control"][0]["permission_ns"] += 1
            attach(exported, original_admission())

    def test_c_c_load_order_and_positions_cannot_be_rebound(self):
        with self.assertRaisesRegex(ValueError, "order or load"):
            attach(cc_export(), cc_admission() | {"load_id": "other"})
        with self.assertRaisesRegex(ValueError, "one C load"):
            attach(cc_export() | {"one_load_verified": False}, cc_admission())
        with self.assertRaisesRegex(ValueError, "position offset"):
            admission = cc_admission()
            admission["rows"]["C"][22], admission["rows"]["C"][23] = (
                admission["rows"]["C"][23], admission["rows"]["C"][22])
            attach(cc_export(), admission)
        with self.assertRaisesRegex(ValueError, "schema, order or load"):
            attach(cc_export(), cc_admission() | {"physical_order": "OBS_then_C"})

    def test_current_aggregate_without_rows_is_not_reconstructed(self):
        with self.assertRaisesRegex(ValueError, "schema or order"):
            attach(original_export(), {"data": {"paired": {}}})
        result = attach(original_export(), original_admission())
        for field in ("first", "warmup", "control", "treatment"):
            for row in result[field]:
                self.assertNotIn("intent_at_ns", row)
                self.assertNotIn("body_at_ns", row)
                self.assertNotIn("inv", row)
        self.assertFalse(result["cctiming633"]["hot_path_changed"])


if __name__ == "__main__":
    unittest.main()
