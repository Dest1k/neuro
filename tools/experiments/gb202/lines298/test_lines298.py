# SPDX-License-Identifier: MIT
"""Differential and alternating checks for the LINES298 shared-lines prototype."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lines298 import _read_verified, run_suite, split_shared

BENCH = os.environ.get("LINES298_BENCH")
WORKER = os.environ.get("LINES298_WORKER")


class Lines298Tests(unittest.TestCase):
    def test_plain_view_matches_builtin_splitlines(self):
        cases = [b"", b"\n", b"\r", b"\r\n", b"a\n", b"a\r", b"a\r\n",
                 b"a\n\rb\r\nc\r", b"\n\n", b"\r\r", b"\r\n\r\n",
                 b"a\n\nb", b"incomplete"]
        cases.extend(bytes([value]) for value in range(256))
        cases.extend(b"a" + bytes([value]) + b"b" for value in range(256))
        for raw in cases:
            with self.subTest(raw=raw):
                kept, plain = split_shared(raw)
                self.assertEqual(kept, raw.splitlines(keepends=True))
                self.assertEqual(plain, raw.splitlines())

    def test_source_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def refresh291():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    @unittest.skipUnless(BENCH and WORKER,
                         "set LINES298_BENCH and LINES298_WORKER to pinned sources")
    def test_differential_and_alternating_pair_cost(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            report = run_suite(BENCH, WORKER, temp)
        self.assertEqual(report["schema"], "lines298.v1")
        self.assertEqual(len(report["differential"]), 14)
        self.assertTrue(all(row["same"] for row in report["differential"]))
        self.assertEqual([(row["rows_per_rank"], row["extra_frames"])
                          for row in report["series"]],
                         [(100, 0), (1000, 0), (5000, 0), (100, 1000), (100, 5000)])
        for row in report["series"]:
            self.assertGreater(row["original_ms"], 0)
            self.assertGreater(row["shared_ms"], 0)
            self.assertGreater(row["ratio"], 0)


if __name__ == "__main__":
    unittest.main()
