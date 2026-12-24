# SPDX-License-Identifier: MIT
"""Pinned-source equivalence checks for the isolated FENCE289 prototype."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fence289 import _read_verified, load_engine, run_suite

BENCH = os.environ.get("FENCE289_BENCH")
WORKER = os.environ.get("FENCE289_WORKER")


class Fence289Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected_before_execution(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def extend():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    @unittest.skipUnless(BENCH and WORKER,
                         "set FENCE289_BENCH and FENCE289_WORKER to pinned sources")
    def test_full_and_incremental_still_paths(self):
        engine = load_engine(BENCH, WORKER)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            report = run_suite(engine, temp, sizes=(100, 1000))
        self.assertEqual(report["schema"], "fence289.v1")
        rows = {row["name"]: row for row in report["scenarios"]}
        for name in ("already-read-pending", "new-held-tail", "mixed-records-use-full"):
            row = rows[name]
            self.assertIsNone(row["full_error"], name)
            self.assertIsNone(row["fast_error"], name)
            self.assertTrue(row["same_state"], name)
            self.assertTrue(row["final_replay"], name)
        self.assertEqual(rows["already-read-pending"]["mode"], "fast")
        self.assertEqual(rows["new-held-tail"]["mode"], "fast")
        self.assertEqual(rows["mixed-records-use-full"]["mode"], "full")
        late = rows["late-ack-rejected"]
        self.assertEqual(late["mode"], "full")
        self.assertIsNotNone(late["full_error"])
        self.assertEqual(late["full_error"], late["fast_error"])
        self.assertTrue(late["same_state"])
        for name in ("nonmonotonic-tail-rejected", "changed-prefix-rejected",
                     "phase-boundary-rejected", "second-epoch-rejected",
                     "worker-state-rejected"):
            self.assertFalse(rows[name]["direct"])
            self.assertIsNotNone(rows[name]["fast_error"], name)
        self.assertEqual(len(report["benchmark"]), 2)
        for row in report["benchmark"]:
            self.assertGreater(row["bytes_per_rank"], 0)
            self.assertGreater(row["full_ms"], 0)
            self.assertGreater(row["fast_ms"], 0)


if __name__ == "__main__":
    unittest.main()
