# SPDX-License-Identifier: MIT
"""Numerical COLDTAIL655 counterexample under the existing rank predicates."""
import unittest

PULSE_NS = 5_000_000
RESET_RELEASE_NS = 300_000_000
GRID = 61440


def current_credit(grant_to_done_ns, revoke_to_ack_ns, reset_to_release_ns, tiles):
    values = (grant_to_done_ns, revoke_to_ack_ns, reset_to_release_ns, tiles)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("nonnegative integer evidence required")
    return {
        "completion_within_until": 0 <= grant_to_done_ns <= PULSE_NS,
        "ack_within_revoke_pulse": 0 <= revoke_to_ack_ns <= PULSE_NS,
        "reset_release_within_limit": 0 <= reset_to_release_ns <= RESET_RELEASE_NS,
        "tiles_match": tiles == GRID,
    }


class ColdTail655Tests(unittest.TestCase):
    def test_observed_range_endpoints_fail_completion_and_ack_not_release(self):
        # Only published range endpoints; no per-rank values are invented.
        submit_done = [106_326_000, 132_979_000]
        revoke_ack = [103_729_000, 130_484_000]
        reset_release = [6_343_000, 12_793_000]
        for done, ack, release in zip(submit_done, revoke_ack, reset_release):
            with self.subTest(done=done, ack=ack):
                result = current_credit(done, ack, release, GRID)
                self.assertFalse(result["completion_within_until"])
                self.assertFalse(result["ack_within_revoke_pulse"])
                self.assertTrue(result["reset_release_within_limit"])
                self.assertTrue(result["tiles_match"])
                self.assertFalse(all(result.values()))

    def test_exact_existing_boundaries_are_not_off_by_one(self):
        result = current_credit(PULSE_NS, PULSE_NS, RESET_RELEASE_NS, GRID)
        self.assertTrue(all(result.values()))
        for index in range(3):
            values = [PULSE_NS, PULSE_NS, RESET_RELEASE_NS, GRID]
            values[index] += 1
            self.assertFalse(all(current_credit(*values).values()))
        self.assertFalse(all(current_credit(PULSE_NS, PULSE_NS, 0, GRID + 1).values()))

    def test_negative_or_noninteger_evidence_is_rejected(self):
        for values in ((-1, 0, 0, GRID), (0, -1, 0, GRID), (0, 0, -1, GRID),
                       (0, 0, 0, True), (0.0, 0, 0, GRID)):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    current_credit(*values)


if __name__ == "__main__":
    unittest.main()
