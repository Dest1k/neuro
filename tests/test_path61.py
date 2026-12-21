import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/experiments/gb202/path61"))

from gateway_admission3 import Admission
from gateway_witness3 import Barrier
from rehearsal import (
    GATEWAY_SHA,
    NS,
    OLD_GATEWAY_SHA,
    Manifest,
    Rehearsal,
    Refusal,
    check_recovery_timer,
)
from test_gb202_maintenance_read import WHEN, Source, check
from test_vmqueue111 import _schedule


class Path61Tests(unittest.TestCase):
    def ready(self):
        row = Rehearsal()
        row.prepare()
        row.advance(1)
        row.close()
        row.refuse_new()
        row.advance(1)
        row.drain()
        row.hold()
        return row

    def finish_pair(self, row):
        row.grant("t", "nonce-t")
        row.advance(6)
        row.clear("t")
        row.advance(1)
        row.grant("c", "nonce-c")
        row.advance(6)
        row.clear("c")
        row.reopen()
        return row.verify()

    def test_success_after_long_preparation(self):
        row = Rehearsal()
        row.prepare()
        row.advance(400)
        row.close()
        row.refuse_new()
        row.advance(1)
        row.drain()
        row.advance(1)
        row.hold()
        row.advance(1)
        result = self.finish_pair(row)
        self.assertTrue(result["ok"])
        self.assertEqual(result["elapsed_ns"], 16 * NS)
        self.assertEqual((result["admitted"], result["completed"], result["refused"]), (2, 2, 1))
        self.assertEqual(result["unknown"], 0)
        self.assertIsNone(row.inflight)
        self.assertFalse(row.marker or row.filter or row.neuro_context or row.srb_hold)
        self.assertEqual(row.sources.timers, {
            "apt-daily": "active",
            "apt-daily-upgrade": "disabled",
            "metadata": "active",
        })

    def test_independent_review_does_not_recall(self):
        row = self.ready()
        row.authority.review("INDEPENDENT WORK other-task R1")
        row.grant("t", "nonce-t")
        row.cancel()
        self.assertTrue(row.verify()["access_open"])

    def test_same_action_and_global_stop_recall(self):
        for action in ("replace", "stop"):
            with self.subTest(action=action):
                row = self.ready()
                getattr(row.authority, action)()
                with self.assertRaisesRegex(Refusal, "authority recalled"):
                    row.grant("t", "nonce-t")
                row.cancel()
                self.assertTrue(row.verify()["access_open"])

    def test_old_gateway_sha_is_rejected(self):
        row = Rehearsal(Manifest(gateway_sha=OLD_GATEWAY_SHA))
        with self.assertRaisesRegex(Refusal, "stale gateway"):
            row.prepare()
        self.assertFalse(row.event_spent)
        self.assertEqual(GATEWAY_SHA[:8], "c58c23ea")

    def test_own_recovery_timer_is_scoped_not_global(self):
        own = {"unit": "return.timer", "service": "return.service", "next": 100, "state": "waiting", "active": True}
        check_recovery_timer([own], own, 200)
        for changed in (
            dict(own, service="other.service"),
            dict(own, next=99),
            dict(own, state="dead"),
            {"unit": "other.timer", "service": "other.service", "next": 100, "state": "waiting", "active": True},
        ):
            with self.subTest(changed=changed):
                with self.assertRaisesRegex(Refusal, "competing timer"):
                    check_recovery_timer([changed], own, 200)

    def test_package_transaction_is_never_interrupted(self):
        row = Rehearsal()
        row.sources.package_active = True
        before = dict(row.sources.timers)
        with self.assertRaisesRegex(Refusal, "package transaction active"):
            row.prepare()
        self.assertTrue(row.sources.package_active)
        self.assertEqual(row.sources.timers, before)
        self.assertIsNone(row.inflight)

    def test_power_on_has_no_catchup_install(self):
        row = Rehearsal()
        self.assertEqual(row.sources.power_on(), {"install": False, "restart": False, "catchup": False})

    def test_duplicate_stage_is_rejected_and_return_still_works(self):
        row = self.ready()
        row.grant("t", "nonce-t")
        with self.assertRaisesRegex(Refusal, "stage replay"):
            row.grant("t", "other-nonce")
        self.assertTrue(row.neuro_context)
        row.cancel()
        self.assertTrue(row.verify()["resources"])

    def test_c_requires_clear_and_fresh_nonce(self):
        row = self.ready()
        row.grant("t", "shared-nonce")
        with self.assertRaisesRegex(Refusal, "GPU busy"):
            row.grant("c", "other-nonce")
        row.clear("t")
        with self.assertRaisesRegex(Refusal, "nonce replay"):
            row.grant("c", "shared-nonce")
        row.grant("c", "other-nonce")
        row.clear("c")
        row.reopen()
        self.assertTrue(row.verify()["ok"])

    def test_c_clear_freshness_is_strict(self):
        row = self.ready()
        row.grant("t", "nonce-t")
        row.clear("t")
        row.advance(5)
        with self.assertRaisesRegex(Refusal, "T.clear stale"):
            row.grant("c", "nonce-c")
        row.cancel()
        self.assertTrue(row.verify()["access_open"])

    def test_deadline_is_monotonic_and_abort_still_reopens(self):
        row = self.ready()
        row.advance(301)
        with self.assertRaisesRegex(Refusal, "stage expired"):
            row.grant("t", "nonce-t")
        row.cancel()
        result = row.verify()
        self.assertFalse(result["ok"])
        self.assertTrue(result["access_open"] and result["resources"])
        self.assertGreater(result["elapsed_ns"], 300 * NS)

    def test_neuro_context_blocks_stock_return(self):
        row = self.ready()
        row.grant("t", "nonce-t")
        with self.assertRaisesRegex(Refusal, "NEURO context still present"):
            row.reopen()
        self.assertFalse(row.stock_running)
        row.cancel()
        result = row.verify()
        self.assertTrue(result["resources"] and row.stock_running)

    def test_gateway_generation_change_is_rejected(self):
        row = self.ready()
        row.manifest = replace(row.manifest, gateway_generation="c" * 32)
        with self.assertRaisesRegex(Refusal, "gateway generation changed"):
            row.grant("t", "nonce-t")
        row.cancel()
        self.assertTrue(row.verify()["resources"])

    def test_event_cannot_be_replayed(self):
        row = Rehearsal()
        row.prepare()
        with self.assertRaisesRegex(Refusal, "event already spent"):
            row.prepare()
        row.advance(1)
        row.close()
        row.advance(1)
        row.drain()
        row.hold()
        self.finish_pair(row)
        with self.assertRaisesRegex(Refusal, "event already spent"):
            row.prepare()

    def test_finalizer_removes_marker_filter_and_restores_timers(self):
        row = Rehearsal()
        row.prepare()
        row.close()
        self.assertTrue(row.marker and row.filter)
        row.cancel()
        result = row.verify()
        self.assertTrue(result["access_open"] and result["resources"])
        self.assertFalse(row.marker or row.filter)
        self.assertEqual(row.sources.timers["metadata"], "active")
        self.assertEqual(row.sources.timers["apt-daily-upgrade"], "disabled")

    def test_existing_unknown_requires_exact_reconciliation(self):
        admission = Admission()
        token, _ = admission.decide(lambda: (None, None))
        admission.finish(token, False)
        row = admission.snapshot(None, 0)
        row.update(pid=4200, generation="a" * 32, at=10)
        with self.assertRaises(ValueError):
            Barrier(4200, "a" * 32, row, 9, 10)
        barrier = Barrier(4200, "a" * 32, row, 9, 10,
                          reconciled=(4200, "a" * 32, 10, 1))
        self.assertEqual(barrier.base["unknown"], 1)

    def test_new_unknown_during_drain_blocks(self):
        admission = Admission()
        token, _ = admission.decide(lambda: (None, None))
        before = admission.snapshot(None, 0)
        before.update(pid=4200, generation="a" * 32, at=10)
        barrier = Barrier(4200, "a" * 32, before, 9, 10)
        lease = (11, 11 + 300 * NS)
        admission.observe(lease)
        admission.finish(token, False)
        row = admission.snapshot(lease, 0)
        row.update(pid=4200, generation="a" * 32, at=11)
        with self.assertRaises(ValueError):
            barrier.observe(row, 10, 11, lease)
        with self.assertRaises(ValueError):
            barrier.observe(row, 10, 11, lease)

    def test_controlled_timers_keep_real_conflict_checks(self):
        masked = Source()
        masked.raw = _schedule(modes=("masked", "masked"))
        self.assertIsInstance(check(WHEN - 1, masked, {}), dict)
        active = Source()
        active.raw = _schedule(modes=("active", "active"))
        with self.assertRaises((RuntimeError, ValueError, OSError)):
            check(WHEN, active, {})
        busy = Source()
        busy.raw = _schedule(modes=("masked", "masked"), services=(("active", "running"), ("inactive", "dead")))
        with self.assertRaises((RuntimeError, ValueError, OSError)):
            check(WHEN - 1, busy, {})
        reboot = Source()
        reboot.raw = _schedule(modes=("masked", "masked"))
        reboot.reboot = True
        with self.assertRaises((RuntimeError, ValueError, OSError)):
            check(WHEN - 1, reboot, {})


if __name__ == "__main__":
    unittest.main()
