"""Reproduce the CPU comparison from the saved observations only."""
import json
from pathlib import Path
import statistics
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "gb202-proofcache1-20261219"
sys.path.insert(0, str(ROOT / "tools"))
from experiments.gb202.proofcache_cpu import prewarm


class ProofCacheTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((DATA / "paired.json").read_text())

    def test_direct(self):
        direct = json.loads((DATA / "direct.json").read_text())
        self.assertEqual(direct["length"], 5120 * 4096)
        for key, n, median in (("cold_job_ns", 32, 7743270.5),
                               ("cold_thread_ns", 16, 6144166),
                               ("warm_ns", 64, 4399.5)):
            self.assertEqual(len(direct[key]), n)
            self.assertEqual(statistics.median(direct[key]), median)

    def test_separate_origins(self):
        stats = prewarm.summarize(self.data)
        self.assertEqual(stats["pairs"], 16)
        self.assertEqual(stats["entry_to_verdict"]["median_ns"], 4802712.5)
        self.assertEqual(stats["entry_to_ack"]["median_ns"], 4846813)
        self.assertEqual(stats["hold_to_ack"]["median_ns"], 861402)
        self.assertEqual(stats["hold_to_ack"]["faster"], 5)
        self.assertEqual(stats["prep_median_ns"], 3186909)
        self.assertEqual(stats["read_before_verdict"], 32)
        self.assertEqual(stats["dropped_before_verdict"], 32)

    def test_reject_wrong_ack_pair_and_marker(self):
        late = self.data["samples"][1]["records"][0]
        d = late["delay_ns"]
        for obj, key, wrong in ((self.data, "hold", 4), (d, "ack", d["renewal"] + 1),
                                (d, "ack", d["verdict"] - 1), (d, "prep_end", 1),
                                (late, "proof_sha256", "0" * 64), (late["counts"], "submits", 2)):
            with self.subTest(key=key):
                original = obj[key]
                obj[key] = wrong
                with self.assertRaises(AssertionError):
                    prewarm.summarize(self.data)
                obj[key] = original


if __name__ == "__main__":
    unittest.main()
