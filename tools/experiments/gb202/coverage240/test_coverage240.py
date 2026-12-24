# SPDX-License-Identifier: MIT
"""Retrospective coverage on synthetic integer timelines only."""
from itertools import combinations, groupby, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverage240 import gaps


def reference(start, end, intervals):
    """Mark each unit cell independently and group consecutive uncovered cells."""
    def uncovered(t):
        return not any(left <= t < right for left, right in intervals)

    result = []
    for missing, run in groupby(range(start, end), key=uncovered):
        if missing:
            cells = list(run)
            result.append((cells[0], cells[-1] + 1))
    return result


class Coverage(unittest.TestCase):
    def test_clipping_and_touching(self):
        rows = [(16, 18), [0, 12], (12, 14), (17, 21), (23, 29)]
        self.assertEqual(gaps(10, 25, rows), [(14, 16), (21, 23)])
        self.assertEqual(rows, [(16, 18), [0, 12], (12, 14), (17, 21), (23, 29)])
        self.assertEqual(gaps(10, 25, [(0, 10), (25, 30)]), [(10, 25)])

    def test_empty_full_and_nested(self):
        self.assertEqual(gaps(0, 1, []), [(0, 1)])
        self.assertEqual(gaps(0, 8, [(0, 4), (4, 8)]), [])
        self.assertEqual(gaps(1, 4, [(0, 7)]), [])
        self.assertEqual(gaps(1, 12, [(4, 5), (2, 10), (2, 10)]), [(1, 2), (10, 12)])

    def test_large_sparse_timestamps(self):
        edge = 2**128
        self.assertEqual(gaps(0, edge + 1, [(1, edge-1), (edge, edge+2)]),
                         [(0, 1), (edge-1, edge)])

    def test_bad_windows_and_intervals(self):
        for a, b in ((-1, 2), (0, -1), (1, 1), (3, 2), (False, 2), (0, True),
                     (0.0, 3), (0, 2.0), ("1", 2), (1, None)):
            with self.subTest(a=a, b=b):
                with self.assertRaises(ValueError):
                    gaps(a, b, [])
                # Validate even rows outside an already covered window.
                with self.assertRaises(ValueError):
                    gaps(10, 20, [(10, 20), (a, b)])
        for rows in (None, (), "12", {1: 2}, [1], [()], [[0]], [(0, 1, 2)], ["12"]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                gaps(0, 1, rows)

    def test_exhaustive_ordered_lists(self):
        intervals = list(combinations(range(6), 2))
        checked = 0
        for size in range(4):
            for batch in product(intervals, repeat=size):
                rows = list(batch)
                for start, end in intervals:
                    self.assertEqual(gaps(start, end, rows), reference(start, end, rows),
                                     (start, end, rows))
                    checked += 1
        self.assertEqual(checked, 54_240)

    def test_exhaustive_subsets(self):
        intervals = list(combinations(range(5), 2))
        checked = 0
        for size in range(len(intervals) + 1):
            for batch in combinations(intervals, size):
                rows = list(batch)
                for start, end in intervals:
                    self.assertEqual(gaps(start, end, rows), reference(start, end, rows),
                                     (start, end, rows))
                    checked += 1
        self.assertEqual(checked, 10_240)


if __name__ == "__main__":
    unittest.main()
