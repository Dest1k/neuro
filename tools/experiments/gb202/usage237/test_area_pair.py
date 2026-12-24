# SPDX-License-Identifier: MIT
"""Synthetic two-client counter arrivals, with no interpolation inside a group."""
from fractions import Fraction
from itertools import combinations_with_replacement, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from area_pair import paired
from phase_area import area


def synthetic_runs():
    # The second body is sent one tick later. Coincident arrivals are legal.
    for left, right in product(combinations_with_replacement(range(4), 2),
                               combinations_with_replacement(range(1, 5), 2)):
        streams = ([(left[0], 1), (left[1], 3)], [(right[0], 2), (right[1], 5)])
        inputs, reference = [], []
        for client, rows in enumerate(streams):
            body = 1 - client
            first = streams[body][0][0]
            total = rows[-1][1]
            inputs.append((total, *area(client, 4, rows, body, first)))
            # Independent oracle. Charge each group only for the ticks before
            # its arrival, weighted by that group's increment in the counter.
            sums = [0, 0, 0]
            previous = 0
            for when, cumulative in rows:
                for tick in range(client, when):
                    phase = 0 if tick < body else 1 if tick < first else 2
                    sums[phase] += cumulative - previous
                previous = cumulative
            reference.append(tuple(Fraction(v, total) for v in sums))
        yield inputs, reference


class AreaPair(unittest.TestCase):
    def test_grouped_streams(self):
        runs = list(synthetic_runs())
        checked = 0
        for (a, ref_a), (b, ref_b) in product(runs, repeat=2):
            phases = tuple(tuple(y - x for x, y in zip(earlier, later))
                           for earlier, later in zip(ref_a, ref_b))
            totals = tuple(sum(row) for row in phases)
            self.assertEqual(paired(a, b), dict(phases=phases, totals=totals,
                                                 worst=max(totals), client=totals.index(max(totals))))
            checked += 1
        self.assertEqual(checked, 10_000)

    def test_compare_each_client_before_taking_maximum(self):
        # The slowest absolute client changes. A maximum taken before
        # subtraction would give 8 - 10 = -2 instead of 8 - 3 = +5.
        a = [(2, 20, 0, 0), (3, 0, 9, 0)]
        b = [(2, 8, 0, 0), (3, 0, 21, 3)]
        self.assertEqual(paired(a, b)["totals"], (-6, 5))
        self.assertEqual(paired(a, b)["worst"], 5)
        self.assertEqual(paired(a, b)["client"], 1)
        self.assertEqual(paired(b, a)["totals"], (6, -5))
        self.assertEqual(paired(a[::-1], b[::-1])["client"], 0)

    def test_negative_tie_and_exact_precision(self):
        n = 2**70 + 1
        a = [(n, 0, n, 0), (2*n, 2*n, 0, 0)]
        b = [(n, 0, n - 1, 0), (2*n, 2*n - 2, 0, 0)]
        result = paired(a, b)
        self.assertEqual(result["worst"], Fraction(-1, n))
        self.assertEqual(result["client"], 0)
        self.assertTrue(all(type(x) is Fraction for row in result["phases"] for x in row))
        self.assertEqual(paired(a, a)["totals"], (0, 0))

    def test_rejects_bad_rows_and_per_client_volume_changes(self):
        row = (1, 1, 1, 1)
        valid = [row, (2, 1, 1, 1)]
        invalid = [None, [], [row], valid + [row], tuple(valid), valid[::-1]]
        for bad in (None, 42, [1] * 4, (), row[:3], row + (1,), (0, 1, 1, 1)):
            invalid.append([bad, valid[1]])
        for i in range(4):
            for bad in (False, True, 1.0, -1, "1"):
                invalid.append([row[:i] + (bad,) + row[i+1:], valid[1]])
        for bad in invalid:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    paired(valid, bad)
                with self.assertRaises(ValueError):
                    paired(bad, valid)


if __name__ == "__main__":
    unittest.main()
