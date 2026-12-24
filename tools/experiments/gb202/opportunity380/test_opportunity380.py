# SPDX-License-Identifier: MIT
"""Bounded two-stream first-content opportunity assessment."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from opportunity380 import assess_opportunity

CLOCK = "host:monotonic"


def stream(first, end, *, clock_id=CLOCK, signature="sig", trace_id="trace-1",
           content_first=True, generation=1, empty_steps=0):
    return dict(first_text_ns=first, end_ns=end, start_ns=0,
                clock_id=clock_id, signature=signature, trace_id=trace_id,
                content_first=content_first, generation=generation,
                empty_steps=empty_steps)


class Opportunity380Tests(unittest.TestCase):
    def assess(self, streams, *, now_ns=30, stop_by_ns=90, observed_at_ns=30,
               expires_ns=100, error_ns=0):
        return assess_opportunity(streams, now_ns=now_ns, stop_by_ns=stop_by_ns,
                                  observed_at_ns=observed_at_ns,
                                  expires_ns=expires_ns, error_ns=error_ns,
                                  clock_id=CLOCK)

    def test_last_first_content_leaves_bounded_opportunity(self):
        result = self.assess([stream(10, 60), stream(20, 80)])
        self.assertEqual(result["status"], "opportunity")
        self.assertEqual(result["last_first_content_ns"], 20)
        self.assertEqual(result["earliest_end_ns"], 60)
        self.assertEqual(result["deadline_ns"], 60)
        self.assertEqual(result["lower_ns"], 30)
        self.assertEqual(result["admission"], "external-required")
        self.assertFalse(result["execution_proven"])
        self.assertIsNone(result["pool_accepted_work"])

    def test_exact_deadline_equality_has_no_positive_window(self):
        result = self.assess([stream(10, 60), stream(60, 80)], now_ns=60)
        self.assertEqual(result["status"], "no-opportunity")
        self.assertEqual(result["reason"], "no-positive-window")

    def test_uncertainty_produces_unknown_not_false_presence(self):
        result = self.assess([stream(10, 25), stream(20, 25)], error_ns=5)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "uncertain-window")
        self.assertGreater(result["upper_ns"], 0)

    def test_clock_mismatch_is_unknown(self):
        result = self.assess([stream(10, 60), stream(20, 80, clock_id="other-clock")])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "clock-mismatch")

    def test_signature_and_trace_mismatch_are_not_composable(self):
        result = self.assess([stream(10, 60), stream(20, 80, signature="other")])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "identity-mismatch")
        result = self.assess([stream(10, 60), stream(20, 80, trace_id="other")])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "identity-mismatch")

    def test_first_reasoning_is_not_first_content(self):
        result = self.assess([stream(10, 60), stream(20, 80, content_first=False)])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "content-unproven")

    def test_expired_or_backdated_observation_is_rejected(self):
        result = self.assess([stream(10, 60), stream(20, 80)], now_ns=95, expires_ns=90)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "stale-evidence")
        result = self.assess([stream(10, 60), stream(20, 80)], observed_at_ns=40)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "stale-evidence")

    def test_stop_before_last_content_is_stale_not_an_opportunity(self):
        result = self.assess([stream(10, 60), stream(20, 80)], stop_by_ns=15)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "stale-evidence")

    def test_empty_steps_do_not_create_or_extend_proof(self):
        result = self.assess([stream(10, 60, empty_steps=2), stream(20, 80, empty_steps=2)])
        self.assertEqual(result["status"], "opportunity")
        self.assertEqual(result["last_first_content_ns"], 20)
        self.assertEqual(result["earliest_end_ns"], 60)

    def test_generation_reset_is_unknown(self):
        result = self.assess([stream(10, 60), stream(20, 80, generation=2)])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "generation-mismatch")

    def test_stop_expiry_is_independent_of_visible_end(self):
        result = self.assess([stream(10, 60), stream(20, 80)], stop_by_ns=50)
        self.assertEqual(result["status"], "opportunity")
        self.assertEqual(result["deadline_ns"], 50)
        self.assertEqual(result["lower_ns"], 20)

    def test_report_binds_visibility_opportunity_and_external_admission(self):
        report = json.loads((REPO / "reports" / "opportunity380-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "opportunity380.v1")
        self.assertEqual(report["task_id"], "NEURO-OPPORTUNITY380-20261224")
        self.assertTrue(report["visibility_opportunity_not_admission"])
        self.assertTrue(report["inner_outer_bounds_distinct"])
        self.assertTrue(report["external_engine_gpu_required"])
        self.assertTrue(report["no_full_hold_added"])
        self.assertFalse(report["hardware_used"])


if __name__ == "__main__":
    unittest.main()
