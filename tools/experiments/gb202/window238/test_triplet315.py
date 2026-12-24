# SPDX-License-Identifier: MIT
"""Check timing pairs, permutations and rejection of incomplete observations."""
from itertools import combinations, permutations
from math import ceil
from pathlib import Path
from random import Random
from statistics import median_high
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.triplet315 import triplet


ORDERS = tuple(permutations(range(3)))
BLOCK = tuple(tuple((key, 0, 0) for key in order) for order in ORDERS)


def reference(rows, left, right, column):
    early, late = [], []
    for row in rows:
        a, b = [next(x for x in row if x[0] == key) for key in (left, right)]
        values = early if row.index(a) < row.index(b) else late
        values.append(a[column] - b[column])
    deltas = early + late
    p95 = sorted(deltas)[ceil(95 * len(deltas) / 100) - 1]
    return (median_high(deltas), p95, sum(x > 0 for x in deltas),
            median_high(early), median_high(late))


class TripletTests(unittest.TestCase):
    def test_pair_first_and_keep_order_effect(self):
        # Both separate upper medians are 100, but the paired median is 90.
        a = (1, 2, 3, 100, 101, 102)
        b = (100, 101, 102, 10, 11, 12)
        rows = tuple(tuple((key, (x, y, 0)[key], 200) for key in order)
                     for order, x, y in zip(ORDERS, a, b, strict=True))
        self.assertEqual(median_high(a) - median_high(b), 0)
        wait, total = triplet(rows)[0]
        self.assertEqual(wait, (90, 90, 3, -99, 90))
        self.assertEqual(total, (0, 0, 0, 0, 0))

    def test_balanced_blocks_including_upper_limit(self):
        rng = Random(315)

        def sample(key):
            wait = rng.randrange(500)
            return key, wait, wait + rng.randrange(100)

        for blocks in (1, 2, 3, 4, 10, 19, 1000):
            rows = tuple(tuple(sample(k) for k in order)
                         for _ in range(blocks) for order in rng.sample(ORDERS, 6))
            expected = tuple(tuple(reference(rows, a, b, col) for col in (1, 2))
                             for a, b in combinations(range(3), 2))
            with self.subTest(blocks=blocks):
                self.assertEqual(triplet(rows), expected)

    def test_maximum_and_negative_deltas(self):
        maximum = 2**63 - 1
        rows = tuple(tuple((k, maximum if k else 0, maximum) for k in order)
                     for order in ORDERS)
        self.assertEqual(triplet(rows)[0][0], (-maximum, -maximum, 0, -maximum, -maximum))

    def test_balance_is_local_to_each_six(self):
        # Same global counts as two balanced blocks. Each local block is invalid.
        mixed = BLOCK[:3] * 2 + BLOCK[3:] * 2
        three_orders = (BLOCK[0], BLOCK[5], BLOCK[3]) * 2
        for rows in (three_orders, mixed, BLOCK + three_orders, BLOCK[:1] * 6):
            with self.assertRaises(ValueError):
                triplet(rows)

    def test_missing_data_or_non_tuple(self):
        for rows in ((), BLOCK[:-1], BLOCK + BLOCK[:1], BLOCK * 1001, list(BLOCK),
                     (list(BLOCK[0]),) + BLOCK[1:], (BLOCK[0][:-1],) + BLOCK[1:]):
            with self.assertRaises(ValueError):
                triplet(rows)

    def test_bad_measurements(self):
        bad = ((False, 1, 1), (0, True, 1), (0, 0, False), (0, 1.0, 1),
               (3, 0, 0), (-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 2**63),
               (0, 21_763_985, 21_754_785), (0, 0), [0, 0, 0])
        for item in bad:
            with self.subTest(measurement=item), self.assertRaises(ValueError):
                triplet(((item, *BLOCK[0][1:]), *BLOCK[1:]))
