# SPDX-License-Identifier: MIT
from fractions import Fraction
import unittest

from calendar398 import required_decode_rate, resume_work, union_ns


class Calendar398Test(unittest.TestCase):
    def test_overlapping_clients_are_counted_once(self):
        intervals = [(20, 25), (0, 10), (5, 15), (25, 30)]
        self.assertEqual(union_ns(intervals), 25)

    def test_resume_is_charged_per_gap_not_against_the_total(self):
        result = resume_work([100, 1000, 300], 300, 2)
        self.assertEqual(result, Fraction(1400, 1_000_000_000))

    def test_short_gaps_cannot_create_negative_work(self):
        self.assertEqual(resume_work([0, 100, 299], 300, 100), 0)

    def test_break_even_includes_busy_work_and_extra_transition_cost(self):
        result = required_decode_rate(
            hold_gap_work=120,
            partial_gap_work=20,
            hold_busy_work=5,
            partial_busy_work=5,
            extra_partial_cost_work=10,
            verified_decode_ns=2_000_000_000,
        )
        self.assertEqual(result, 55)

    def test_lower_coverage_gives_the_conservative_threshold(self):
        common = dict(hold_gap_work=120, partial_gap_work=20,
                      extra_partial_cost_work=10)
        lower = required_decode_rate(verified_decode_ns=1_000_000_000, **common)
        higher = required_decode_rate(verified_decode_ns=2_000_000_000, **common)
        self.assertEqual((lower, higher), (110, 55))

    def test_zero_coverage_has_no_finite_threshold_for_a_deficit(self):
        self.assertIsNone(required_decode_rate(
            hold_gap_work=1, partial_gap_work=0, verified_decode_ns=0))
        self.assertEqual(required_decode_rate(
            hold_gap_work=0, partial_gap_work=0, verified_decode_ns=0), 0)

    def test_invalid_inputs_are_rejected(self):
        cases = (
            lambda: union_ns([(1, 1)]),
            lambda: resume_work([-1], 0, 1),
            lambda: resume_work([1], 0, True),
            lambda: required_decode_rate(
                hold_gap_work=0, partial_gap_work=-1, verified_decode_ns=1),
        )
        for call in cases:
            with self.subTest(call=call):
                with self.assertRaises(ValueError):
                    call()


if __name__ == "__main__":
    unittest.main()
