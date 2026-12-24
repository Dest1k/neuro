# SPDX-License-Identifier: MIT
"""Pair by actual sequence, reject the partial series and verify source projections."""
from itertools import product
import json
import os
from pathlib import Path
import unittest

if __package__:
    from . import edge313
else:
    import edge313


SOURCE = os.environ.get("WINDOW238_EDGE313")
BLOCKS = [json.loads(line) for line in Path(__file__).with_name("edge313.jsonl").read_text().splitlines()]
DELAYED = [b for b in BLOCKS if b["scenario"] != "immediate"]


class EdgeReview(unittest.TestCase):
    def test_orders_and_paired_wins(self):
        names = ("immediate", "before-first-sleep", "beyond-two-sleeps", "staggered")
        self.assertEqual([(b["scenario"], b["cost"]) for b in BLOCKS],
                         list(product(names, (0, 2000))))
        observed = []
        for b in BLOCKS:
            self.assertEqual(len(b["groups"]), 6)
            result = edge313.measure(b["groups"])
            observed.append(tuple((p[0][2], p[1][2]) for p in result))
        self.assertEqual(observed, [
            ((3, 4), (2, 3), (2, 3)), ((4, 3), (3, 3), (4, 3)),
            ((6, 6), (6, 6), (2, 2)), ((6, 6), (6, 6), (2, 2)),
            ((6, 6), (6, 6), (1, 1)), ((6, 6), (6, 6), (4, 4)),
            ((6, 6), (6, 6), (5, 5)), ((6, 6), (6, 6), (4, 5)),
        ])
        groups = BLOCKS[0]["groups"]
        with self.assertRaises(ValueError):
            edge313.measure(groups[:3] * 2)

    def test_delayed_only(self):
        for metric, baseline, poll in (
            ("wait_ns", (36, 0, 1830906.5, (18, 18)), (18, 0, -24100, (8, 10))),
            ("cycle_ns", (36, 0, 1902357.5, (18, 18)), (19, 0, 50800.5, (9, 10))),
            ("cpu_ns", (2, 0, -1206798.5, (1, 1)), (19, 0, 156801, (9, 10))),
            ("loops", (0, 18, -0.5, (0, 0)), (30, 5, 6, (16, 14))),
        ):
            self.assertEqual(edge313.contrast(DELAYED, 0, 2, metric), baseline)
            self.assertEqual(edge313.contrast(DELAYED, 1, 2, metric), poll)

    def test_notification_count(self):
        def counts(blocks):
            return [r[-1] for b in blocks for g in b["groups"] for r in g if r[0] == 2]
        self.assertEqual(counts(BLOCKS[:2]), [0] * 12)
        self.assertEqual(max(counts(DELAYED)), 3)

    @unittest.skipUnless(SOURCE, "requires the original research reports")
    def test_source(self):
        src = Path(SOURCE)
        self.assertEqual(edge313.project((src / "edge-wait313-20261224.json").read_bytes()), BLOCKS)
        with self.assertRaisesRegex(ValueError, "unscored block"):
            edge313.project((src / "edge-wait313-partial-orders.json").read_bytes())
