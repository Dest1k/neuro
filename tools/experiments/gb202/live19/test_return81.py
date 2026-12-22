"""CPU-only counterexamples for RETURN81. No external state is read."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from return81 import classify_return


def state(**changes):
    row = dict(access_ok=True, prior_delivery_complete=True, engine_ready=True,
               services_ok=True, independent_return_ready=True, hardware_ok=True,
               telemetry_fresh=True, identity_ok=True, control_fresh=True,
               miner_state="running", demand_active=False, demand_pause=False,
               context_cards=list(range(4)), within_300=True)
    row.update(changes)
    return classify_return(**row)


class Return81(unittest.TestCase):
    def test_a07_service_and_management_do_not_fabricate_compute(self):
        result = state(miner_state="paused", demand_active=True, demand_pause=True,
                       context_cards=[])
        self.assertEqual(result, dict(service_restored=True, management_restored=True,
                                      compute_ready=False, return_complete=False,
                                      reason="paused-on-demand"))
        result = state(miner_state="transition", context_cards=[])
        self.assertTrue(result["service_restored"])
        self.assertFalse(result["management_restored"])
        self.assertFalse(result["compute_ready"])
        self.assertEqual(result["reason"], "management-unconfirmed")

    def test_pause_before_contexts_then_real_resume(self):
        paused = state(miner_state="paused", demand_active=True, demand_pause=True,
                       context_cards=[])
        self.assertTrue(paused["management_restored"])
        self.assertFalse(paused["compute_ready"])
        resumed = state()
        self.assertEqual(resumed["reason"], "ready")
        self.assertTrue(resumed["return_complete"])

    def test_demand_transition_must_yield_before_management_success(self):
        result = state(demand_active=True, miner_state="running")
        self.assertFalse(result["management_restored"])
        self.assertEqual(result["reason"], "demand-not-yielded")
        result = state(demand_active=True, miner_state="paused", demand_pause=True,
                       context_cards=[])
        self.assertTrue(result["management_restored"])
        self.assertFalse(result["compute_ready"])
        result = state(demand_active=True, miner_state="paused", demand_pause=False,
                       context_cards=[])
        self.assertFalse(result["management_restored"])
        self.assertFalse(result["compute_ready"])

    def test_stopped_hung_stale_or_wrong_identity_never_proves_ready(self):
        for changes in (dict(miner_state="stopped"), dict(miner_state="hung"),
                        dict(control_fresh=False), dict(telemetry_fresh=False),
                        dict(identity_ok=False)):
            with self.subTest(changes=changes):
                result = state(**changes)
                self.assertFalse(result["return_complete"])
                self.assertFalse(result["compute_ready"])
                self.assertNotEqual(result["reason"], "ready")

    def test_http_process_and_freeze_are_not_compute_contexts(self):
        result = state(miner_state="paused", demand_active=True, demand_pause=True,
                       context_cards=[])
        self.assertTrue(result["service_restored"])
        self.assertFalse(result["compute_ready"])
        partial = state(context_cards=[0, 1, 2])
        self.assertFalse(partial["compute_ready"])
        self.assertEqual(partial["reason"], "compute-unconfirmed")
        for cards in ([0, 0, 1, 2], ["0", 1, 2, 3]):
            with self.subTest(cards=cards):
                with self.assertRaises(ValueError):
                    state(context_cards=cards)

    def test_delivery_hardware_and_300_second_budget_remain_mandatory(self):
        for changes in (dict(prior_delivery_complete=False), dict(hardware_ok=False),
                        dict(independent_return_ready=False), dict(within_300=False)):
            with self.subTest(changes=changes):
                self.assertFalse(state(**changes)["return_complete"])
        hardware_failure = state(hardware_ok=False)
        self.assertFalse(hardware_failure["compute_ready"])
        self.assertFalse(hardware_failure["service_restored"])

    def test_access_failure_is_not_hidden_by_compute_contexts(self):
        result = state(access_ok=False)
        self.assertTrue(result["compute_ready"])
        self.assertFalse(result["service_restored"])
        self.assertEqual(result["reason"], "service-unconfirmed")
        self.assertFalse(result["return_complete"])


if __name__ == "__main__":
    unittest.main()
