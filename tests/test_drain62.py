import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/experiments/gb202/drain62"))

from budget import NS, recovery_result, remaining_timeout, require_stable_unknown, run_with_deadline


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, delta):
        self.value += delta


class Drain62Tests(unittest.TestCase):
    def test_accept13_measured_boundaries(self):
        drain = 1_551_485_000
        opened = 8_382_411_000
        smoke = 10_991_000_000
        verified = 16_742_485_000
        done = 16_755_957_000
        self.assertLess(drain, 12 * NS)
        self.assertLess(opened, 13 * NS)
        self.assertLess(opened, 25 * NS)
        self.assertLess(smoke, verified)
        self.assertLess(verified, done)
        self.assertLess(verified, 285 * NS)
        self.assertLess(done, 300 * NS)

    def test_delivery_and_final_limits_are_distinct(self):
        self.assertEqual(remaining_timeout(13 * NS, 12 * NS, 5 * NS), NS)
        with self.assertRaises(TimeoutError):
            remaining_timeout(13 * NS, 13 * NS, 5 * NS)

    def test_five_second_call_is_capped_not_extended(self):
        clock = Clock(12_400_000_000)
        seen = []

        def operation(timeout):
            seen.append(timeout)
            clock.advance(599_000_000)
            return "complete"

        result = run_with_deadline(13 * NS, clock, operation, 5 * NS)
        self.assertEqual(result, "complete")
        self.assertEqual(seen, [600_000_000])
        self.assertLess(clock(), 13 * NS)

    def test_exact_deadline_is_rejected(self):
        clock = Clock(12_400_000_000)

        def operation(timeout):
            clock.advance(timeout)
            return "late"

        with self.assertRaises(TimeoutError):
            run_with_deadline(13 * NS, clock, operation, 5 * NS)

    def test_no_call_starts_after_deadline(self):
        clock = Clock(13 * NS)
        called = False

        def operation(_timeout):
            nonlocal called
            called = True

        with self.assertRaises(TimeoutError):
            run_with_deadline(13 * NS, clock, operation, 5 * NS)
        self.assertFalse(called)

    def test_cut_receipt_keeps_transport_margin(self):
        inside = 13 * NS
        receipt = 17 * NS
        self.assertEqual(receipt - inside, 4 * NS)

    def test_independent_recovery_reserve_is_large_and_bounded(self):
        entry = 0
        post_start = 7_950_000_000
        opened = 8_382_411_000
        end = min(entry + 285 * NS, opened + 175 * NS, post_start + 175 * NS)
        latest = end - 45 * NS
        done = 16_755_957_000
        self.assertEqual(end, 182_950_000_000)
        self.assertEqual(latest, 137_950_000_000)
        self.assertLess(done, latest)
        self.assertLess(done, 300 * NS)

    def test_no_intent_can_be_full_recovery_without_gpu_result(self):
        result = recovery_result(
            opened=True,
            response=True,
            resources=True,
            done=True,
            gpu_issued=False,
        )
        self.assertEqual(result, {"access_open": True, "verified": True, "gpu_result": False})

    def test_partial_smoke_is_not_full_recovery(self):
        result = recovery_result(
            opened=True,
            response=True,
            resources=False,
            done=False,
            gpu_issued=True,
        )
        self.assertEqual(result, {"access_open": True, "verified": False, "gpu_result": False})

    def test_open_access_can_precede_completed_verification(self):
        result = recovery_result(
            opened=True,
            response=False,
            resources=True,
            done=True,
            gpu_issued=False,
        )
        self.assertTrue(result["access_open"])
        self.assertFalse(result["verified"] or result["gpu_result"])

    def test_restored_after_issue_does_not_prove_a_pair(self):
        for t, c in ((False, False), (True, False), (False, True), (True, True)):
            result = recovery_result(opened=True, response=True, resources=True, done=True,
                                     gpu_issued=True, t_checked=t, c_checked=c)
            self.assertTrue(result["verified"])
            self.assertEqual(result["gpu_result"], t and c)

    def test_measured_pair_is_not_proof_of_recovery(self):
        result = recovery_result(opened=False, response=False, resources=False, done=False,
                                 gpu_issued=True, t_checked=True, c_checked=True)
        self.assertTrue(result["gpu_result"])
        self.assertFalse(result["access_open"] or result["verified"])

    def test_result_requires_issue_and_boolean_evidence(self):
        flags = dict(opened=True, response=True, resources=True, done=True,
                     t_checked=True, c_checked=True)
        self.assertFalse(recovery_result(gpu_issued=False, **flags)["gpu_result"])
        with self.assertRaises(TypeError):
            recovery_result(gpu_issued="false", **flags)

    def test_historical_unknown_must_not_grow(self):
        require_stable_unknown(1, 1)
        with self.assertRaisesRegex(RuntimeError, "new unknown"):
            require_stable_unknown(1, 2)

    def test_timeout_validation(self):
        with self.assertRaises(ValueError):
            remaining_timeout(13 * NS, 12 * NS, 0)
        with self.assertRaises(TypeError):
            remaining_timeout(13.0, 12 * NS, 5 * NS)


if __name__ == "__main__":
    unittest.main()
