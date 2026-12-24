# SPDX-License-Identifier: MIT
from itertools import product
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from claim_bounds import bounds


def sample(claim, other, write, sync):
    def timer(t):
        return dict(total_ns=t, calls=1)
    return dict(width=32, completed=32, span_ns=claim + other + 7,
                timers=dict(claim=timer(claim), run_batch=timer(7),
                            rewrite=timer(write), file_sync=timer(sync // 2),
                            directory_sync=timer(sync - sync // 2)))


class ClaimBounds(unittest.TestCase):
    def test_published(self):
        rows = json.loads((here / "profiles.json").read_bytes())
        self.assertEqual(bounds(rows["B44"]), dict(
            other_ns=1610444264, rewrite_ns=(25493309952, 27103754216),
            sync_ns=(21002041247, 22612485511)))
        for row in rows.values():
            b = bounds(row)
            self.assertLessEqual(b["sync_ns"][1], b["rewrite_ns"][1])
            self.assertGreater(b["sync_ns"][0], 0)

    def test_cell_model(self):
        # A cell is unoccupied, rewrite only, or sync within a rewrite.
        # Enumerate feasible placements without using the bound formula.
        for n in range(1, 7):
            for c in range(n + 1):
                placements = {}
                for cells in product(range(3), repeat=n):
                    w, s = n - cells.count(0), cells.count(2)
                    placements.setdefault((w, s), []).append(
                        (c - cells[:c].count(0), cells[:c].count(2)))
                for (w, s), overlaps in placements.items():
                    b = bounds(sample(c, n - c, w, s))
                    for key, counts in zip(("rewrite_ns", "sync_ns"), zip(*overlaps)):
                        self.assertEqual(b[key], (min(counts), max(counts)))

    def test_reject_ambiguity(self):
        valid = sample(10, 4, 12, 8)
        bad = sample(10, 4, 12, 8)
        bad["timers"]["directory_sync"]["calls"] += 1
        for row in (bad, dict(valid, span_ns=15), dict(valid, width=True),
                    dict(valid, completed=31), sample(10, 4, 13, 14),
                    sample(10, 4, 15, 3), sample(10, 4, 10, -1)):
            with self.assertRaises(ValueError):
                bounds(row)


if __name__ == "__main__":
    unittest.main()
