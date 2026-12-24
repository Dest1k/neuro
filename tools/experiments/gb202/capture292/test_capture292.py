# SPDX-License-Identifier: MIT
"""Validate CAPTURE292 measurements and immutable-state counterexamples."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture292 import load_b56, run_suite, typed_equal
from fence289 import _read_verified

BENCH = os.environ.get("CAPTURE292_BENCH")
WORKER = os.environ.get("CAPTURE292_WORKER")


class Capture292Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def frozen():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    def test_typed_comparison_rejects_float_leaves(self):
        for left, right in ((-0.0, 0.0), (float("nan"), float("nan"))):
            with self.subTest(left=left, right=right):
                with self.assertRaises(ValueError):
                    typed_equal(left, right)

    @unittest.skipUnless(BENCH and WORKER,
                         "set CAPTURE292_BENCH and CAPTURE292_WORKER to pinned sources")
    def test_cost_breakdown_and_state_counterexamples(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            report = run_suite(BENCH, WORKER, temp)
        self.assertEqual(report["schema"], "capture292.v1")
        self.assertEqual([row["rows_per_rank"] for row in report["output_series"]],
                         [100, 1000, 5000])
        self.assertEqual([row["extra_frames"] for row in report["frame_series"]],
                         [0, 1000, 5000])
        for series in (report["output_series"], report["frame_series"]):
            for row in series:
                self.assertGreater(row["pause"]["other_ns"], 0)
                self.assertGreater(row["still"]["other_ns"], 0)
                self.assertEqual(row["still"]["frozen_bytes"],
                                 2 * row["pause"]["frozen_bytes"])
                self.assertGreater(row["pair_cost"]["marshal_ms"], 0)
                self.assertGreater(row["pair_cost"]["typed_ms"], 0)
        cases = {row["name"]: row for row in report["state_cases"]}
        for name in ("delivery", "second_epoch", "worker_state", "older_frame",
                     "bool_vs_int_epoch", "mapping_order"):
            self.assertTrue(cases[name]["marshal_changed"], name)
            self.assertTrue(cases[name]["typed_changed"], name)
        self.assertTrue(cases["second_epoch"]["small_changed"])
        for name in ("delivery", "worker_state", "older_frame", "bool_vs_int_epoch",
                     "mapping_order"):
            self.assertFalse(cases[name]["small_changed"], name)
        self.assertFalse(cases["bool_vs_int_epoch"]["dict_changed"])
        self.assertFalse(cases["mapping_order"]["dict_changed"])
        for field in ("marshal_changed", "typed_changed", "small_changed", "dict_changed"):
            self.assertFalse(cases["unchanged"][field])
            self.assertFalse(cases["fresh_fields_ignored"][field])


if __name__ == "__main__":
    unittest.main()
