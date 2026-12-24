# SPDX-License-Identifier: MIT
"""Exact integrals of observed grouped counters, with no interpolation or token ITL."""
from itertools import combinations, combinations_with_replacement, product
import json
from pathlib import Path
import unittest

if __package__:
    from .deficit import deficit
else:
    from deficit import deficit


def oracle(a, b):
    """Look up both counters from scratch on each distinct interval."""
    edges = sorted({0, *(t for t, _ in a), *(t for t, _ in b)})
    total_a = total_b = duration = peak = 0
    for start, end in zip(edges, edges[1:]):
        left = max((n for t, n in a if t <= start), default=0)
        right = max((n for t, n in b if t <= start), default=0)
        width = end - start
        total_a += max(0, left - right) * width
        total_b += max(0, right - left) * width
        duration += width if left > right else 0
        peak = max(peak, left - right)
    return total_a, total_b, duration, peak


def samples(c, own_start):
    times = [c["usage_initial_ns"], *c["chunk_ns"]]
    origin = c["marks_ns"]["start"] if own_start else 0
    return [(t - origin, n) for t, n in zip(times, c["usage_cumulative"], strict=True)]


def weighted_time(rows):
    previous = total = 0
    for time, count in rows:
        total += time * (count - previous)
        previous = count
    return total


def ordered(leg):
    return sorted(leg["clients"], key=lambda c: c["marks_ns"]["body"])


def observations(number):
    return json.loads(Path(__file__).with_name(f"clients{number}-relative.json").read_bytes())


class GroupedDeficit(unittest.TestCase):
    def test_bad_rows(self):
        valid = [(1, 1)]
        limit = 1 << 63
        invalid = [None, [], ((0, 1),), [[0, 1]], [()], [(0,)], [(1, 1, 1)],
                   [(0, 0)], [(0, 2)], [(0, 1), (0, 1)], [(1, 0), (0, 1)],
                   [(0, 2), (1, 1)]]
        for x in (-1, limit, True, 1.0, "1", None):
            invalid.extend(([(x, 1)], [(x, 0), (2, 1)], [(0, x), (1, 1)]))
        for bad in invalid:
            for a, b in ((bad, valid), (valid, bad)):
                with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                    deficit(a, b)
        with self.assertRaises(ValueError):
            deficit([(1, 0)], [(1, 0)])
        with self.assertRaises(ValueError):
            deficit([(1, limit)], [(1, limit)])

    def test_simultaneous_updates_and_plateaus(self):
        # Both jump at 2 and 6. Neither instantaneous jump creates an
        # extra interval or a transient peak.
        a = [(0, 1), (2, 4), (4, 4), (6, 9)]
        b = [(0, 0), (2, 5), (6, 9)]
        self.assertEqual(deficit(a, b), (2, 4, 2, 1))
        self.assertEqual(deficit(b, a), (4, 2, 4, 1))
        self.assertEqual(deficit(a, a), (0, 0, 0, 0))
        self.assertEqual(deficit([(0, 1)], [(0, 1)]), (0, 0, 0, 0))

    def test_exact_wide_products(self):
        high = (1 << 63) - 1
        self.assertEqual(deficit([(0, high)], [(high, high)]),
                         (high * high, 0, high, high))

    def test_small_grids(self):
        # Every nonempty subset of four observation times. Counts may
        # plateau, skip intermediate levels or start above zero.
        cases = []
        for n in range(1, 5):
            for times in combinations(range(4), n):
                for prefix in combinations_with_replacement(range(3), n-1):
                    cases.append(list(zip(times, (*prefix, 2), strict=True)))
        for a, b in product(cases, repeat=2):
            self.assertEqual(deficit(a, b), oracle(a, b))

    def test_measured_pairs_in_body_order(self):
        # (area A ahead, area B ahead, time A ahead, maximum A lead)
        # Units are counter increments * ns, ns, and counter increments.
        # The second sender starts at a different offset on either leg.
        records = (
            (294, "A46", "B57", (2, 1),
             (1495908070, 69917664, 256957735, 7),
             (1240815713, 72120528, 213758590, 6),
             (1389261941, 67331940, 239297726, 6)),
            (297, "A47", "B58", (1, 2),
             (33302354189, 0, 611873686, 90),
             (34028780933, 0, 599393005, 90),
             (33459921989, 0, 596430198, 90)),
        )
        for case, control, ran, order, first, second_common, second_own in records:
            data = observations(case)
            self.assertEqual((data["clock"], data["unit"], data["origin"]),
                             ("CLOCK_BOOTTIME", "ns", "earliest client start per leg"))
            left, right = ordered(data[control]), ordered(data[ran])
            self.assertEqual(tuple(c["index"] for c in left), order)
            self.assertEqual(tuple(c["index"] for c in right), (1, 2))
            for own_start, second in ((False, second_common), (True, second_own)):
                for ca, cb, expected in zip(left, right, (first, second), strict=True):
                    with self.subTest(case=case, index=ca["index"], own=own_start):
                        a, b = samples(ca, own_start), samples(cb, own_start)
                        for rows in a, b:
                            self.assertEqual((rows[0][1], rows[-1][1]), (0, 192))
                        self.assertEqual((len(a), len(b)), (33 if case == 294 else 34, 34))
                        self.assertEqual(deficit(a, b), expected)
                        self.assertEqual(oracle(a, b), expected)
                        self.assertEqual(deficit(b, a), oracle(b, a))
                        # Signed area equals the difference of counter-weighted
                        # observation times. No sub-portion times are inferred.
                        self.assertEqual(expected[0] - expected[1],
                                         weighted_time(b) - weighted_time(a))


if __name__ == "__main__":
    unittest.main()
