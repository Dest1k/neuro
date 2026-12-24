# SPDX-License-Identifier: MIT
"""Counter delivery only. The neighboring request boundaries are synthetic."""
from itertools import combinations, combinations_with_replacement
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase_area import area


class PhaseArea(unittest.TestCase):
    def test_integer_timelines(self):
        # Independent oracle: count the outstanding units at each integer tick.
        checked = 0
        for size in range(1, 5):
            for times in combinations_with_replacement(range(1, 6), size):
                for counts in combinations(range(1, 6), size):
                    rows = list(zip(times, counts))
                    outstanding = [counts[-1] - max((n for t, n in rows if t <= tick), default=0)
                                   for tick in range(1, 5)]
                    for body, first in combinations_with_replacement(range(7), 2):
                        expected = [0, 0, 0]
                        for tick, units in enumerate(outstanding, 1):
                            expected[(tick >= body) + (tick >= first)] += units
                        self.assertEqual(area(1, 5, rows, body, first), tuple(expected))
                        checked += 1
                    self.assertEqual(rows, list(zip(times, counts)))
        self.assertEqual(checked, 24_500)

    def test_large_sparse_stream(self):
        base, n = 2**80, 2**70
        rows = [[base, 1], (base + n, n + 1)]
        self.assertEqual(area(base, base + n, rows, base + 1, base + n - 1),
                         (n, n * (n - 2), n))
        self.assertEqual(rows, [[base, 1], (base + n, n + 1)])

    def test_usage237_synthetic_neighbor(self):
        stream = json.loads(Path(__file__).with_name("summary.json").read_bytes())
        rows = stream["chunks"]
        self.assertEqual(rows[-1][1], stream["total_generated"])
        self.assertEqual(stream["total_generated"], 192)
        # No second request was observed. Both cuts are artificial, in ns.
        body, first = 1_000_000_000, 1_500_000_000
        result = area(0, stream["done_ns"], rows, body, first)
        self.assertEqual(result, (191_652_541_656, 74_550_411_700, 38_198_683_063))
        self.assertEqual(sum(result), 304_401_636_419)
        # Each counter increment contributes only up to the event reporting it.
        for cut, partial in ((body, result[0]), (first, sum(result[:2])),
                             (stream["done_ns"], sum(result))):
            previous = total = 0
            for t, n in rows:
                total += (n - previous) * min(cut, t)
                previous = n
            self.assertEqual(total, partial)

    def test_invalid_inputs(self):
        for rows in (None, (), [], [(2, 1, 3)], [2], ["12"], [(0, 1)], [(5, 1)],
                     [(3, 1), (2, 2)], [(1, 1), (2, 1)], [(1, 2), (2, 1)],
                     [(2, 0)], [(True, 1)], [(2, True)], [(2.0, 1)], [(2, "1")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                area(1, 4, rows, 0, 4)
        for limits in ((0, 0, 0, 1), (3, 2, 0, 1), (-1, 4, 0, 1), (0, 4, -1, 1),
                       (0, 4, 3, 2), (False, 4, 0, 1), (0, True, 0, 1),
                       (0, 4, False, 1), (0, 4, 0, True), (0, 4, 0, 2.0)):
            start, end, body, first = limits
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                area(start, end, [(1, 1)], body, first)


if __name__ == "__main__":
    unittest.main()
