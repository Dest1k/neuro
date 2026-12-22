"""CPU-only checks for PHASE75. No driver, GPU, service or grant."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase75 import CALL_COUNT, FRESH_NS, RESPONSE_NS, PhaseBoundary
from test_transition8 import A16, A22


def calls(start, end):
    return [(start, end)] * CALL_COUNT


class Phase75(unittest.TestCase):
    def test_archived_crossing_is_replaced_by_new_sample(self):
        for trace in (A16, A22):
            with self.subTest(trace=trace):
                guard = PhaseBoundary()
                start, _, release = trace.change
                self.assertFalse(guard.authorize(start, release, calls(start, start + 1)))
                guard.confirm_release(release)
                start, _, end = trace.following
                self.assertLessEqual(end - release, FRESH_NS)
                self.assertTrue(guard.authorize(start, end, calls(start, start + 1)))

    def test_cross_boundary_is_not_authorization_even_after_late_return(self):
        guard = PhaseBoundary()
        release = 500_000_000
        guard.confirm_release(release)
        self.assertFalse(guard.authorize(release - 100, release + 100,
                                         calls(release - 100, release - 99)))
        self.assertFalse(guard.failed)
        self.assertTrue(guard.authorize(release, release + FRESH_NS,
                                        calls(release, release + 1)))
        accepted = guard.accepted
        self.assertFalse(guard.authorize(release - 100, release + FRESH_NS + 100,
                                         calls(release - 100, release - 99)))
        self.assertEqual(guard.accepted, accepted)
        self.assertFalse(guard.failed)

    def test_first_fresh_sample_uses_release_epoch(self):
        for extra in (0, 1):
            guard = PhaseBoundary()
            guard.confirm_release(1_000_000_000)
            start = guard.released + 100
            end = guard.released + FRESH_NS + extra
            args = start, end, calls(start, start + 1)
            if extra:
                with self.assertRaisesRegex(ValueError, "freshness"):
                    guard.authorize(*args)
            else:
                self.assertTrue(guard.authorize(*args))

    def test_second_freshness_limit_uses_new_accepted_start(self):
        for extra in (0, 1):
            guard = PhaseBoundary()
            guard.confirm_release(1_000_000_000)
            first_start = guard.released + 100
            first_end = first_start + 100_000_000
            self.assertTrue(guard.authorize(first_start, first_end,
                                            calls(first_start, first_start + 1)))
            start = first_end + 1
            end = first_start + FRESH_NS + extra
            args = start, end, calls(start, start + 1)
            if extra:
                with self.assertRaisesRegex(ValueError, "freshness"):
                    guard.authorize(*args)
            else:
                self.assertTrue(guard.authorize(*args))

    def test_all_25_completed_calls_are_required(self):
        guard = PhaseBoundary()
        guard.confirm_release(0)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            guard.authorize(0, 1, calls(0, 1)[:-1])
        guard = PhaseBoundary()
        guard.confirm_release(0)
        bad = calls(0, 1)
        bad[24] = (0, -1)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            guard.authorize(0, 1, bad)

    def test_response_limit_is_not_a_shutdown_timeout(self):
        guard = PhaseBoundary()
        guard.check_response(RESPONSE_NS, 0)
        with self.assertRaisesRegex(ValueError, "unresponsive"):
            guard.check_response(RESPONSE_NS + 1, 0)
        with self.assertRaisesRegex(ValueError, "terminal"):
            guard.confirm_release(RESPONSE_NS + 1)
        guard = PhaseBoundary()
        guard.confirm_release(0)
        guard.check_response(FRESH_NS, 0)
        with self.assertRaisesRegex(ValueError, "unresponsive"):
            guard.check_response(FRESH_NS + 1, 0)

    def test_release_starts_the_post_release_response_window(self):
        guard = PhaseBoundary()
        release = 300_000_000
        guard.confirm_release(release)
        guard.check_response(release, 0)
        guard.check_response(release + FRESH_NS, 0)
        with self.assertRaisesRegex(ValueError, "unresponsive"):
            guard.check_response(release + FRESH_NS + 1, 0)

    def test_late_return_cannot_clear_first_fault(self):
        guard = PhaseBoundary()
        with self.assertRaisesRegex(ValueError, "unresponsive"):
            guard.check_response(RESPONSE_NS + 1, 0)
        with self.assertRaisesRegex(ValueError, "terminal"):
            guard.authorize(0, 1, calls(0, 1))
        self.assertIsNone(guard.released)

    def test_long_accept36_cycle_gets_no_handoff(self):
        guard = PhaseBoundary()
        self.assertFalse(guard.authorize(0, 306_104_000, calls(0, 1)))
        guard.check_response(306_104_000, 306_104_000)
        self.assertIsNone(guard.accepted)


if __name__ == "__main__":
    unittest.main()
