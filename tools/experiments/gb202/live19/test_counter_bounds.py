"""Local deterministic checks for asynchronous counter snapshots."""
from itertools import combinations, combinations_with_replacement, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from counter_bounds import common_window, counter_bounds, fleet_bounds


class CounterBounds(unittest.TestCase):
    def test_serialized_reads(self):
        samples = [(1, 0), (3, 5), (5, 6), (7, 9), (9, 15), (11, 17)]
        # A load in the same tick can precede a later increment at that tick.
        self.assertEqual(counter_bounds(samples, 1, 7), (9, 9))
        self.assertEqual(counter_bounds(samples, 1, 7, read_before_stamp=True), (3, 17))
        fleet = {str(i): samples for i in range(4)}
        self.assertEqual(fleet_bounds(fleet, 1, 7, read_before_stamp=True), (12, 68))
        fleet["2"] = samples[:-1]
        with self.assertRaises(ValueError):
            fleet_bounds(fleet, 1, 7, read_before_stamp=True)
        with self.assertRaises(ValueError):
            counter_bounds(samples, 1, 7, read_before_stamp=1)

    def test_delayed_stamps_contain_true_change(self):
        # Enumerate monotone counters and every load time between stamps.
        stamps = (0, 2, 4, 6, 8)
        for increments in combinations_with_replacement(range(9), 3):
            counts = [sum(i <= t for i in increments) for t in range(9)]
            for reads in product(*(range(a, b + 1) for a, b in zip(stamps, stamps[1:]))):
                samples = list(zip(stamps, (counts[t] for t in (0, *reads))))
                for start, end in ((0, 1), (1, 5), (2, 4), (0, 5)):
                    lo, hi = counter_bounds(samples, start, end, read_before_stamp=True)
                    self.assertLessEqual(lo, counts[end] - counts[start])
                    self.assertGreaterEqual(hi, counts[end] - counts[start])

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


class CommonWindow(unittest.TestCase):
    def test_warmup_and_touching_restarts(self):
        ranks = {str(i): [(i, 200)] for i in range(4)}
        self.assertEqual(common_window(ranks, 10, 60), (13, 73))
        ranks["1"] = [(0, 60), (60, 130)]
        self.assertEqual(common_window(ranks, 10, 60), (70, 130))
        ranks["2"] = [(0, 60), (60, 129)]
        self.assertIsNone(common_window(ranks, 10, 60))

    def test_against_exhaustive_intersections(self):
        choices = [[], [(0, 5)], [(1, 4)], [(0, 2), (2, 5)], [(1, 2), (3, 5)]]
        for runs in product(choices, repeat=4):
            ranks = dict(zip("0123", runs))
            for warmup, length in ((0, 1), (1, 2), (2, 3)):
                starts = [max(a for a, _ in group) + warmup for group in product(*runs)
                          if max(a for a, _ in group) + warmup + length <= min(b for _, b in group)]
                expected = (min(starts), min(starts) + length) if starts else None
                self.assertEqual(common_window(ranks, warmup, length), expected)

    def test_validate_before_return(self):
        ranks = {str(i): [(0, 100)] for i in range(4)}
        for runs in ([(0, 100), (99, 150)], [(0, True)], [(0, 0)], [(-1, 2)], [(0,)], ()):
            for first in ([], [(0, 100)]):
                with self.assertRaises(ValueError):
                    common_window({**ranks, "0": first, "3": runs}, 10, 60)
        for args in ((ranks, False, 1), (ranks, -1, 1), (ranks, 0, 0),
                     (ranks, 0, True), (ranks, 0, 1.0), ({}, 0, 1)):
            with self.assertRaises(ValueError):
                common_window(*args)


if __name__ == "__main__":
    unittest.main()
