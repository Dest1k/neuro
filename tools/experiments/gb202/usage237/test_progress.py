# SPDX-License-Identifier: MIT
"""Grouped progress comparisons. All changes to the saved stream are synthetic."""
from itertools import combinations_with_replacement, product
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from progress import compare


class Progress(unittest.TestCase):
    def test_summary_and_synthetic_delay(self):
        chunks = json.loads(Path(__file__).with_name("summary.json").read_bytes())["chunks"]
        self.assertEqual(compare(chunks, chunks), dict(
            total=192, max_lag_ns=0, max_lead_ns=0, late_count=0, lag_area_ns=0))
        synthetic = [(time + 25_000_000, count) for time, count in chunks]
        self.assertEqual(compare(chunks, synthetic), dict(
            total=192, max_lag_ns=25_000_000, max_lead_ns=0,
            late_count=192, lag_area_ns=4_800_000_000))
        self.assertEqual(compare(synthetic, chunks), dict(
            total=192, max_lag_ns=0, max_lead_ns=25_000_000, late_count=0, lag_area_ns=0))

    def test_crossing_and_simultaneous_updates(self):
        a = [(2, 3), (5, 5), (5, 6), (9, 8)]
        b = [(0, 1), (5, 4), (8, 8)]
        self.assertEqual(compare(a, b), dict(
            total=8, max_lag_ns=3, max_lead_ns=2, late_count=4, lag_area_ns=12))
        self.assertEqual(compare(a, b), compare([(2, 3), (5, 6), (9, 8)], b))
        self.assertEqual(compare(b, a), dict(
            total=8, max_lag_ns=2, max_lead_ns=3, late_count=3, lag_area_ns=4))

    def test_large_jump(self):
        n = 2**256
        self.assertEqual(compare([(0, n)], [(0, 1), (3, n)]), dict(
            total=n, max_lag_ns=3, max_lead_ns=0, late_count=n-1, lag_area_ns=3*(n-1)))

    def test_invalid_inputs(self):
        good = [(0, 2)]
        for bad in (None, [], ((0, 2),), [None], [()], [(0,)], [(0, 2, 3)], ["12"],
                    [{0: 0, 1: 2}], [(False, 2)], [(0.0, 2)], [("0", 2)], [(-1, 2)],
                    [(0, True), (1, 2)], [(0, 2.0)], [(0, "2")], [(0, 0), (1, 2)],
                    [(0, -1), (1, 2)], [(2, 1), (1, 2)], [(0, 2), (1, 2)],
                    [(0, 3), (1, 2)], [(0, 1)]):
            for args in ((bad, good), (good, bad)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    compare(*args)

    def test_small_group_intersections(self):
        # Independent quadratic oracle over pairs of groups, without token expansion.
        streams = [list(zip(times, counts)) for counts in ((4,), (1, 4), (2, 4), (1, 3, 4))
                   for times in combinations_with_replacement(range(3), len(counts))]
        for a, b in product(streams, repeat=2):
            lag = lead = late = area = left_a = 0
            for ta, right_a in a:
                left_b = 0
                for tb, right_b in b:
                    width = min(right_a, right_b) - max(left_a, left_b)
                    if width > 0:
                        lag, lead = max(lag, tb-ta), max(lead, ta-tb)
                        late += width if tb > ta else 0
                        area += width * max(tb-ta, 0)
                    left_b = right_b
                left_a = right_a
            self.assertEqual(compare(a, b), dict(
                total=4, max_lag_ns=lag, max_lead_ns=lead, late_count=late, lag_area_ns=area))


if __name__ == "__main__":
    unittest.main()
