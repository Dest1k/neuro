"""Local deterministic checks for asynchronous counter snapshots."""
from itertools import combinations, combinations_with_replacement
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from counter_bounds import counter_bounds, fleet_bounds


class CounterBounds(unittest.TestCase):
    def test_exact_and_sparse(self):
        samples = [(0, 4), (2, 10), (6, 12), (9, 20)]
        self.assertEqual(counter_bounds(samples, 2, 6), (2, 2))
        self.assertEqual(counter_bounds(samples, 1, 7), (2, 16))
        self.assertEqual(counter_bounds(samples, 3, 5), (0, 2))

    def test_bounds_attained(self):
        # Exhaust all monotone integer paths between known endpoint values.
        for stamps in ((0, 3, 5), (0, 1, 4, 5)):
            paths = {}
            for inner in combinations_with_replacement(range(5), 4):
                counts = (0, *inner, 4)
                samples = tuple((t, counts[t]) for t in stamps)
                paths.setdefault(samples, []).append(counts)
            for samples, options in paths.items():
                for a, b in combinations(range(6), 2):
                    changes = [counts[b] - counts[a] for counts in options]
                    self.assertEqual(counter_bounds(samples, a, b), (min(changes), max(changes)))

    def test_alignment(self):
        rows = {str(i): [(i, 0), (i+4, 9), (i+8, 15), (i+12, 21)] for i in range(4)}
        self.assertEqual(fleet_bounds(rows, 4, 11), (24, 69))
        with self.assertRaises(ValueError):
            fleet_bounds(rows, 2, 10)
        with self.assertRaises(ValueError):
            fleet_bounds({"0": rows["0"], "3": rows["3"]}, 4, 11)

    def test_invalid(self):
        for samples in ([], None, [(0, 1)], [(1, 0), (2, 4)], [(0, 1), (2, True)],
                        [(0, 1), (2, 0)], [(0, 1), (0, 2)], [(0, -1), (2, 0)],
                        [(0, 1), (2, 2), (3, 0)], [(0, 3), (2, 3, 4)]):
            with self.assertRaises(ValueError):
                counter_bounds(samples, 0, 2)
        for a, b in ((0, 0), (2, 1), (True, 2), (0, 3), (0, 2.0)):
            with self.assertRaises(ValueError):
                counter_bounds([(0, 0), (2, 3)], a, b)


if __name__ == "__main__":
    unittest.main()
