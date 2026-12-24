# SPDX-License-Identifier: MIT
"""Differential and integrated contracts for the FUSED302 prototype."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fused302 import _read_verified, run_suite

BENCH = os.environ.get("FUSED302_BENCH")
WORKER = os.environ.get("FUSED302_WORKER")


class Fused302Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def refresh291():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    @unittest.skipUnless(BENCH and WORKER,
                         "set FUSED302_BENCH and FUSED302_WORKER to pinned sources")
    def test_fused_correctness_and_alternating_cost(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            report = run_suite(BENCH, WORKER, temp)
        self.assertEqual(report["schema"], "fused302.v1")
        self.assertEqual(len(report["differential"]), 16)
        self.assertTrue(all(row["same"] for row in report["differential"]))
        freeze = next(row for row in report["differential"]
                      if row["name"] == "progress-error-freezes-resumes")
        self.assertEqual(freeze["fused"]["value"]["error"],
                         "RuntimeError: non-monotonic progress")
        self.assertEqual(freeze["fused"]["value"]["resumes"], {3: (1050, 1100)})
        missing = next(row for row in report["differential"]
                       if row["name"] == "missing-writes-precedes-progress")
        self.assertEqual(missing["fused"]["error"], "RuntimeError: missing HOLD write bounds")
        self.assertEqual(len(report["integrated"]), 3)
        self.assertTrue(all(row["same"] and row["same_state"]
                            for row in report["integrated"]))
        self.assertEqual(report["integrated"][0]["fused"]["error"],
                         "RuntimeError: missing HOLD write bounds")
        self.assertEqual(report["integrated"][1]["fused"]["error"],
                         "ValueError: inconsistent compute evidence")
        self.assertIsNone(report["integrated"][2]["fused"]["error"])
        self.assertEqual([(row["rows_per_rank"], row["extra_frames"], row["tail"])
                          for row in report["series"]],
                         [(100, 0, None), (1000, 0, None), (5000, 0, None),
                          (100, 1000, None), (100, 5000, None),
                          (1460, 1266, "fast"), (1460, 1266, "fallback")])
        for row in report["series"]:
            self.assertGreater(row["original_ms"], 0)
            self.assertGreater(row["fused_ms"], 0)
            self.assertGreater(row["ratio"], 0)


if __name__ == "__main__":
    unittest.main()
