"""RETIRE72 phase-boundary checks with the real _Trace and no driver."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board


def cards(stock_present):
    return tuple(
        (4096, 75, 0, (101, 201 + i) if stock_present else (201 + i,), 0, 0)
        for i in range(4)
    )


def trace():
    return board._Trace(101, (201, 202, 203, 204))


class TransitionTests(unittest.TestCase):
    def test_pause_cannot_be_hidden_by_an_instant_held_sample(self):
        value = trace()
        value.observe("retiring", 1, 1_000_001, cards(True), 1000)
        with self.assertRaisesRegex((ValueError, RuntimeError), "telemetry gap"):
            value.observe("held", 1_138_204_434, 1_138_204_434, cards(False), 1000)

    def test_prehold_sample_is_not_a_held_baseline(self):
        value = trace()
        value.observe("retiring", 1, 1, cards(True), 1000)
        with self.assertRaises((ValueError, RuntimeError)):
            value.observe("held", 2, 2, cards(True), 1000)

    def test_continuous_samples_cover_the_same_transition(self):
        value = trace()
        value.observe("retiring", 1, 2, cards(True), 1000)
        for lo in (100_000_000, 300_000_000, 500_000_000,
                   700_000_000, 900_000_000, 1_100_000_000):
            value.observe("sample", lo, lo + 1, cards(True), 1000)
        value.observe("held", 1_138_204_434, 1_138_204_435, cards(False), 1000)
        self.assertEqual(value.mode, "held")
        self.assertEqual(value.last, 1_138_204_434)

    def test_exact_gap_and_one_ns_overrun(self):
        value = trace()
        value.observe("retiring", 1, 1, cards(True), 1000)
        value.observe("held", 1 + board.GAP, 1 + board.GAP, cards(False), 1000)
        other = trace()
        other.observe("retiring", 1, 1, cards(True), 1000)
        with self.assertRaisesRegex((ValueError, RuntimeError), "telemetry gap"):
            other.observe("held", 2 + board.GAP, 2 + board.GAP, cards(False), 1000)

    def test_all_25_slots_remain_in_the_sample(self):
        cycle = board.Cycle("sample", 0)
        self.assertEqual(len(cycle.calls), 25)


if __name__ == "__main__":
    unittest.main()
