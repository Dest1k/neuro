"""Synthetic timestamps. No site or NVML access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from retiring_overlap import overlap
from retirement import Cycle


class Overlap(unittest.TestCase):
    def setUp(self):
        self.cycle = Cycle("sample", 1_000_000_000)
        self.cycle.calls[:24] = [(100, 200)] * 24
        self.slots = [0, 5, 6, 11, 12, 17, 18, 23]
        for j, slot in enumerate(self.slots):
            self.cycle.calls[slot] = (j * 100_000, -1)
        self.first = self.cycle.intervals()
        self.cycle.abort()
        for j, slot in enumerate(self.slots):
            self.cycle.calls[slot] = (j * 100_000, 301_000_000 + j * 50_000)
        self.late = self.cycle.intervals()

    def test_parallel_calls_are_not_additive(self):
        result = overlap(self.first, self.late)
        self.assertEqual(result["common_ns"], 300_300_000)
        self.assertEqual(result["pending_slots"], self.slots)
        self.assertEqual(result["never_started"], [24])
        self.assertTrue(all(t > 250_000_000 for t in result["durations_ns"]))
        self.assertTrue(self.cycle.cancel.is_set())

    def test_sample_and_earlier_completions_are_bound(self):
        for slot, fake in [(0, 5), (1, (4, 20)), (2, (100, 201)), (25, (7, 9))]:
            changed = list(self.late)
            changed[slot] = fake
            with self.assertRaises(ValueError):
                overlap(self.first, changed)

    def test_incomplete_or_invalid_call(self):
        for pair in [(0, -1), (-1, 123), (False, 50), (0, -2)]:
            changed = list(self.late)
            changed[1] = pair
            with self.assertRaises(ValueError):
                overlap(self.first, changed)

    def test_no_outstanding_calls(self):
        result = overlap(self.late, self.late)
        self.assertEqual(result["pending_slots"], [])
        self.assertEqual(result["common_ns"], 0)


if __name__ == "__main__":
    unittest.main()
