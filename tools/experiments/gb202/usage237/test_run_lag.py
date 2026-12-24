# SPDX-License-Identifier: MIT
from itertools import combinations_with_replacement, groupby, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from progress import run_lag


def oracle(a, b, tolerance):
    def arrival(rows, k):
        return next(t for t, n in rows if n >= k)

    series = [(k, arrival(b, k) - arrival(a, k) - tolerance)
              for k in range(1, a[-1][1] + 1)]
    blocks = [list(g) for over, g in groupby(series, key=lambda x: x[1] > 0) if over]
    if not blocks:
        return (0, 0, 0)
    best = max(blocks, key=len)
    return best[0][0], best[-1][0], sum(d for k, d in best)


class RunLag(unittest.TestCase):
    def test_equal_length_keep_earlier_even_if_later_area_larger(self):
        a = [(0, 2), (5, 3), (6, 5)]
        b = [(2, 1), (4, 2), (6, 3), (19, 5)]
        self.assertEqual(run_lag(a, b, 1), (1, 2, 4))
        self.assertEqual(run_lag(a, b, 2), (4, 5, 22))
        self.assertEqual(run_lag(b, a, 0), (0, 0, 0))

    def test_large_group_and_saved_list_format(self):
        n = 10**15
        self.assertEqual(run_lag([[0, n]], [[5, 2], [5, n]], 2), (1, n, 3*n))

    def test_inputs(self):
        ok = [(0, 3)]
        for t in (True, -1, 1.0, None):
            with self.assertRaises(ValueError):
                run_lag(ok, ok, t)
        for bad in (None, [], [(1, 1)], [(1, 2), (0, 3)], [(False, 3)], [(1, 3), (2, 3)]):
            with self.assertRaises(ValueError):
                run_lag(ok, bad, 0)

    def test_against_small_exhaustive_reference(self):
        streams = [list(zip(times, counts)) for counts in ((4,), (1, 4), (2, 4), (1, 3, 4))
                   for times in combinations_with_replacement(range(3), len(counts))]
        for a, b, tolerance in product(streams, streams, range(3)):
            self.assertEqual(run_lag(a, b, tolerance), oracle(a, b, tolerance))
