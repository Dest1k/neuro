"""Small independent checks for the archived PROFILE1 intersection analysis."""

import json
import sys
import unittest
from itertools import combinations_with_replacement
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/experiments/gb202"))
import proof_overlap as po


class ProofOverlapTests(unittest.TestCase):
    def test_integer_slot_oracle(self):
        windows = [(a, b) for a in range(5) for b in range(a, 6)]
        for spans in combinations_with_replacement(windows, 3):
            expected = [0] * 5
            for t in range(1, 4):
                busy = sum(t in range(a, b) for a, b in spans)
                expected[busy] += 1
                self.assertEqual(po.at(t, spans), busy)
            self.assertEqual(po.hist(1, 4, spans), expected)

    def test_edges_and_bad_intervals(self):
        self.assertEqual(po.hist(3, 3, [(2, 4)]), [0] * 5)
        self.assertEqual(po.hist(0, 5, [(0, 5)] * 4), [0, 0, 0, 0, 5])
        for a, b, spans in [(0, 5, [(0, 5)] * 5), (1, 0, []), (0, 5, [(3, 2)])]:
            with self.assertRaises(ValueError):
                po.hist(a, b, spans)

    def test_clipping_and_foreign_union(self):
        hit = (0, 2, 6, 11, 12, 12, 13)
        neighbors = [(0, 3), (4, 8), (5, 9)]
        row = po.clipped(hit, 4, 10, neighbors)
        self.assertEqual(row["build_start_others"], 1)
        self.assertEqual(row["verify_start_others"], 2)
        self.assertEqual(row["both_ns"], 6)
        self.assertEqual(row["build_shared_ns"], 2)
        self.assertEqual(row["verify_shared_ns"], 3)
        self.assertEqual(row["both_shared_ns"], 5)
        self.assertEqual(po.clipped(hit, 11, 14, neighbors)["both_ns"], 0)

    def test_absence_at_start_is_not_isolation(self):
        hits = {(0, 0): (0, 1, 2, 7), (0, 8): (8, 9, 10, 15)}
        group = po.stages(hits, {0: [(4, 9), (15, 17)]}, "verify")
        self.assertEqual(group["by_start"][0]["n"], 2)
        self.assertEqual(group["alone"]["n"], 1)
        self.assertEqual(group["joined_later"]["shared_ns"], 3)

    def test_distinct_denominators(self):
        row = po.timeline([(0, 2)] * 4 + [(4, 6)])
        self.assertEqual((row["worker_ns"], row["union_ns"]), (10, 4))
        self.assertEqual((row["shared_worker_pct"], row["four_pct_union"]), (80, 50))

    def test_wrong_archive(self):
        with TemporaryDirectory() as root:
            (Path(root) / "profile1-proof.json").write_text("{}")
            with self.assertRaises(ValueError):
                po.analyze(Path(root))

    def test_published_aggregates(self):
        obj = json.loads((ROOT / "docs/gb202-proof-overlap-20261218.json").read_text())
        self.assertEqual(obj["archive_sha256"], po.DIGEST)
        self.assertEqual(
            [obj[k] for k in ("observations", "matched", "intersecting")], [32, 13, 10]
        )
        self.assertEqual(len(obj["slow"]), 6)
        self.assertEqual(
            [c["peak_through_last_seen"] for c in obj["cycles"] if c["slow"]], [2, 1, 3]
        )
        for key, value in obj["slow_totals"].items():
            self.assertEqual(value, sum(r[key] for r in obj["slow"]))
        (cycle2,) = [r for r in obj["slow"] if r["cycle"] == 2]
        self.assertEqual(cycle2["entry_seen_shared_ns"], 18262)
        self.assertEqual((cycle2["both_ns"], cycle2["both_shared_ns"]), (19822748, 0))
        verify = obj["stages"]["verify"]["alone"]
        self.assertEqual((verify["gt5ms"], verify["n"]), (70, 71))
        self.assertEqual(
            obj["timeline"]["worker_ns"], obj["stages"]["both"]["all"]["total_ns"]
        )


if __name__ == "__main__":
    unittest.main()
