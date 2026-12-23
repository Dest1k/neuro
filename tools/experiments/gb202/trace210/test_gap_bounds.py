# SPDX-License-Identifier: MIT
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gap_bounds import registry, useful_bounds


class Bounds(unittest.TestCase):
    def test_merge_and_boundaries(self):
        rows = [(0, 1, 1, 0), (1, 0, 1, 1), (2, 0, 1, 1), (5, 0, 1, 1)]
        out = useful_bounds([rows], 2)
        self.assertEqual((out["useful_min_ns"], out["useful_max_ns"]), (2, 3))
        # Never charge an unknown left edge as an obligatory cold start.
        warm = [(9, 0, 0, 0), (11, 0, 0, 0)]
        out = useful_bounds([rows, warm], 2)
        self.assertEqual((out["useful_min_ns"], out["useful_max_ns"]), (2, 5))
        self.assertEqual(out["observed_ns"], 7)

    def test_hidden_turnover(self):
        rows = [(0, 0, 0, 0), (10, 0, 1, 1)]
        out = useful_bounds([rows], 1)
        self.assertEqual((out["useful_min_ns"], out["useful_max_ns"]), (0, 10))
        rows = [(0, 2, 2, 0), (10, 2, 3, 1)]
        self.assertEqual(useful_bounds([rows], 0)["useful_max_ns"], 0)

    def test_nonzero_reading_separates_two_possible_gaps(self):
        rows = [(0, 1, 1, 0), (10, 1, 2, 1), (20, 1, 3, 2)]
        self.assertEqual(useful_bounds([rows], 6)["useful_max_ns"], 8)

    def test_incomplete(self):
        for rows in ([], [[]], [[(0, 1, 1, 0)]],
                     [[(0, 1, 1, 0), (10, 0, 1, 2)]]):
            with self.assertRaises(ValueError):
                useful_bounds(rows, 1)
        with self.assertRaises(ValueError):
            useful_bounds([[(0, 0, 0, 0), (3, 0, 0, 0)]], True)
        with self.assertRaises(ValueError):
            registry([(0, [0, dict(revision=1, open=True, pending=1, unknown=0)])])

    def test_subsampling_never_excludes_exact_useful_time(self):
        rng = random.Random(217)
        for _ in range(250):
            active = arrivals = rng.randrange(4)
            completed = 0
            rows = []
            for t in range(60):
                rows.append((t, active, arrivals, completed))
                completed += rng.randrange(active + 1)
                arrivals += rng.randrange(3)
                active = arrivals - completed
            samples = [rows[0], *rng.sample(rows[1:-1], 12), rows[-1]]
            for delay in (0, 1, 2, 5):
                idle = exact = 0
                for _, n, *_ in rows[:-1]:
                    idle = 0 if n else idle + 1
                    exact += idle > delay
                out = useful_bounds([sorted(samples)], delay)
                self.assertLessEqual(out["useful_min_ns"], exact)
                self.assertLessEqual(exact, out["useful_max_ns"])


if __name__ == "__main__":
    unittest.main()
