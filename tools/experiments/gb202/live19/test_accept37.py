"""Synthetic cancelled poll. No NVML access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wait_bounds import initial_budget, outstanding


class WaitEstimates(unittest.TestCase):
    def setUp(self):
        def sample(done):
            intervals = [91, *[(-1, -1)] * 25]
            intervals[1] = (0, 300 if done else -1)
            intervals[6] = (50, 350 if done else -1)
            waits = [None] * 8
            if done:
                waits[:2] = [(2, 70, 10), (7, 0, 12)]
            return dict(intervals=intervals, waits=waits, phase="retiring",
                        samples=8, action="sample", finished=int(done),
                        limit_ns=250, age_ns=418 if done else 251,
                        cycle_ns=355 if done else 191)
        self.first = sample(False)
        self.late = sample(True)

    def test_bounds_for_each_slot_and_intersection(self):
        a, b = outstanding(self.first, self.late)
        self.assertEqual((a["slot"], b["slot"]), (0, 5))
        self.assertEqual(a["wait_ns"], (60, 70))
        self.assertEqual(a["wait_in_overlap_ns"], (10, 70))
        self.assertEqual(a["min_after_wait_ns"], 230)
        self.assertEqual(b["wait_ns"], (0, 0))
        self.assertEqual(b["min_after_wait_ns"], 300)

    def test_wait_may_be_outside_call(self):
        self.late["waits"][0] = (2, 20, 70)
        a, _ = outstanding(self.first, self.late)
        self.assertEqual(a["wait_ns"], (0, 20))
        self.assertEqual(a["min_after_wait_ns"], 280)

    def test_missing_and_inconsistent_are_not_zero(self):
        for item in (None, (2, -1, 10), (2, 311, 10)):
            self.late["waits"][0] = item
            a, _ = outstanding(self.first, self.late)
            self.assertIsNone(a["min_after_wait_ns"])
            self.assertIsNone(a["wait_in_overlap_ns"])

    def test_bound_wait_to_window(self):
        self.late["waits"][0] = (0, 310, 10)
        a, _ = outstanding(self.first, self.late)
        self.assertEqual(a["wait_ns"], (300, 300))
        self.assertEqual(a["wait_in_overlap_ns"], (250, 250))

    def test_freshness_budget_is_an_interval(self):
        self.assertEqual(initial_budget(self.first, self.late), (187, 190))
        for change in (dict(samples=9), dict(age_ns=410), dict(finished=0),
                       dict(cycle_ns=True), dict(limit_ns=251)):
            with self.assertRaises(ValueError):
                initial_budget(self.first, dict(self.late, **change))

    def test_reject_rebound_or_unfinished(self):
        self.late["intervals"][0] += 1
        with self.assertRaises(ValueError):
            outstanding(self.first, self.late)
        self.late["intervals"][0] -= 1
        self.late["intervals"][1] = (0, -1)
        with self.assertRaises(ValueError):
            outstanding(self.first, self.late)

    def test_reject_rewritten_counter(self):
        self.first["intervals"][1] = (0, 300)
        self.first["waits"][0] = (2, 6, 10)
        with self.assertRaises(ValueError):
            outstanding(self.first, self.late)


if __name__ == "__main__":
    unittest.main()
