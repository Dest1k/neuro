# SPDX-License-Identifier: MIT
"""Check BRACKET355 against the unchanged verifier on synthetic counts only."""
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import median
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as reference
from tools.experiments.gb202.window238.bracket355 import Index, MAX_GAP


class Counts(unittest.TestCase):
    def compare(self, events, progress, windows):
        index = Index(events, progress)
        for first, last in windows:
            self.assertEqual(index.count(first, last), reference._counts(events, progress, first, last),
                             (first, last))
        return index

    def test_six_proposed_windows(self):
        unit = 100_000_000
        rows = [(i*unit, n, 0) for i, n in ((0, 0), (1, 1), (2, 1), (3, 2), (5, 3), (9, 4))]
        events = [(i*unit, True) for i in (3, 3, 1, 2, 2, 8, 1)]
        windows = [(i*unit, j*unit) for i, j in ((1, 3), (0, 2), (2, 5), (1, 2), (3, 4), (5, 9))]
        index = self.compare({"0": events}, {"0": rows}, windows)
        self.assertEqual([index.count(*w)["with_progress"] for w in windows], [4, 2, 4, 0, None, None])

    def test_inclusive_limit_duplicate_shared_endpoint_and_one_ns_over(self):
        m = MAX_GAP
        rows = [(0, 0, 0), (m, 1, 0), (2*m, 2, 0), (3*m+1, 3, 0)]
        events = [(m, True), (m, False), (m, True)]
        windows = [(0, 2*m), (0, m), (m, 2*m), (m, m), (2*m, 3*m+1)]
        index = self.compare({1: events}, {1: rows}, windows)
        self.assertEqual([index.count(*w)["with_progress"] for w in windows], [2, 2, 2, None, None])
        self.assertEqual(index.count()["receipts"], 3)
        self.assertEqual(index.count()["verified"], 2)

    def test_all_three_edge_shapes(self):
        # growth, plateau or excessive gap, with all possible boundary cuts.
        for pattern in product(range(3), repeat=3):
            ticks, rows, tiles = [1], [(1, 0, 0)], 0
            for kind in pattern:
                ticks.append(ticks[-1] + MAX_GAP + (kind == 2))
                tiles += kind != 1
                rows.append((ticks[-1], tiles, 0))
            cuts = [t+delta for t in ticks for delta in (-1, 0, 1)]
            events = [(t, ok) for t in reversed(cuts) for ok in (True, False, True)]
            self.compare({"x": events}, {"x": rows}, product(cuts, repeat=2))

    def test_one_unknown_rank(self):
        events = {k: [(1, True)] for k in range(4)}
        progress = {k: [(0, 0, 0), (2, int(k > 0), 0)] for k in events}
        progress[3] = []
        index = self.compare(events, progress, [(0, 2), (1, 2)])
        result = index.count()
        self.assertIsNone(result["with_progress"])
        self.assertEqual([d["with_progress"] for d in result["per_device"].values()], [0, 1, 1, None])

    def test_random_four_rank(self):
        rng = Random(355)
        for _ in range(100):
            events, rows, ticks = {}, {}, [0, 2**63-1]
            for k in range(4):
                t = n = 0
                rows[k] = []
                for i in range(rng.randrange(40)):
                    t += rng.choice((1, MAX_GAP, MAX_GAP+1, rng.randint(2, MAX_GAP)))
                    n += rng.randrange(3)
                    rows[k].append((t, n, 0))
                    ticks.extend((t-1, t, t+1))
                events[k] = [(rng.choice(ticks), rng.choice((True, False))) for _ in range(rng.randrange(60))]
            self.compare(events, rows, [sorted(rng.choices(ticks, k=2)) for _ in range(20)])

    def test_timing_pairs(self):
        raw = json.loads(Path(__file__).with_name("bracket355-local.json").read_bytes())
        self.assertTrue(raw["synthetic_validity"] and raw["synthetic_windows"])
        self.assertEqual(raw["columns"], ["reference", "index_build_and_queries"])
        self.assertEqual(raw["rank_rows"], [1525]*4)
        self.assertEqual(raw["rank_receipts"], [3, 1, 1, 3])
        for case, n in (("whole", 1), ("whole_plus_2", 3), ("whole_plus_16", 17), ("one_sixteenth", 1)):
            data = raw["experiments"][case]
            pairs = data["pairs_ns"]
            self.assertEqual(data["queries"], n)
            self.assertEqual(len(pairs), 24)
            self.assertTrue(all(min(a, b) > 0 for a, b in pairs))
            self.assertEqual(data["medians_ns"], list(map(median, zip(*pairs))))
            self.assertEqual(data["faster"], sum(b < a for a, b in pairs))

    def test_reject_broken_progress(self):
        for stamp, tiles in ((1, 1), (0, 2), (3, 0)):
            with self.assertRaises(ValueError):
                Index({0: []}, {0: [(1, 1, 0), (stamp, tiles, 0)]})
