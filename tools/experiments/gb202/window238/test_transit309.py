# SPDX-License-Identifier: MIT
"""Exact independent vertex enumeration on synthetic two-clock observations."""
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.transit309 import transit


def vertices(rows, ppm):
    # Half planes u*a + v*b <= w, including the two allowed rates.
    r = Fraction(ppm, 10**6)
    planes = [(1, 0, 1+r), (-1, 0, r-1)]
    for s, e, l, f in rows:
        planes.extend([(-e, -1, -s), (l, 1, f)])
    points = set()
    for (u, v, w), (p, q, t) in combinations(planes, 2):
        det = u*q - p*v
        if det:
            a = Fraction(w*q-t*v, det)
            b = Fraction(u*t-p*w, det)
            if all(x*a+y*b <= z for x, y, z in planes):
                points.add((a, b))
    if not points:
        raise ValueError

    def bounds(start, enter, leave, finish):
        before = [a*enter+b-start for a, b in points]
        after = [finish-a*leave-b for a, b in points]
        return min(before), max(before), min(after), max(after)
    return tuple(bounds(*row) for row in rows)


class TransitTests(unittest.TestCase):
    def compare(self, rows, ppm):
        try:
            expected = vertices(rows, ppm)
        except ValueError:
            with self.assertRaises(ValueError):
                transit(rows, ppm)
        else:
            result = transit(rows, ppm)
            self.assertEqual(result, expected)
            self.assertTrue(all(type(t) is Fraction for item in result for t in item))

    def test_exact_or_degenerate(self):
        for ppm in (0, 1, 10_000):
            for rows in (((0, 2, 2, 0),), ((12, 9, 20, 25), (14, 11, 12, 17)),
                         ((0, 0, 0, 0), (1, 0, 0, 1)), ((0, 0, 100, 99),),
                         ((0, 0, 0, 0), (99, 100, 100, 99)),
                         ((2**63-2, 0, 0, 2**63-1),)*16):
                self.compare(rows, ppm)

    def test_random_observations(self):
        rng = Random(309)
        for _ in range(240):
            rows = []
            for _ in range(rng.randrange(1, 7)):
                e = rng.randrange(100_000)
                l = e + rng.randrange(100)
                s = e + 40 - rng.randrange(30)
                f = l + 40 + rng.randrange(-18, 30)
                rows.append((s, e, l, f))
            self.compare(tuple(rows), rng.choice((0, 10, 100, 10_000)))

    def test_invalid_input(self):
        row = (1, 2, 3, 4)
        for rows in ((), (row,)*17, [row], (list(row),), ((1, 2, 3),), ((1, 4, 3, 5),),
                     ((True, 1, 2, 3),), ((1, 2., 3, 4),), ((-1, 0, 1, 2),), ((0, 0, 0, 2**63),)):
            with self.assertRaises(ValueError):
                transit(rows, 1)
        for ppm in (False, 1., -1, 10_001):
            with self.assertRaises(ValueError):
                transit((row,), ppm)
