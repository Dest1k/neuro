# SPDX-License-Identifier: MIT
"""Check published negative evidence independently of the private gateway."""
import json
from pathlib import Path
import unittest


CASE = json.loads(Path(__file__).with_name('a43-relative.json').read_bytes())


class AbortedControl(unittest.TestCase):
    def test_prebody_is_not_delivery(self):
        self.assertIs(CASE["comparable"], False)
        result = CASE["outcome"]
        self.assertIs(result["delivery_unknown"], True)
        self.assertIsNone(result["model_requests"])
        self.assertIsNone(result["delivery"])
        self.assertEqual(result["confirmed_exits"], 0)
        self.assertIs(result["comparison_eligible"], False)
        self.assertIs(result["success"], False)
        self.assertEqual(len(CASE["clients"]), 2)
        for client, delay in zip(CASE["clients"], (956540, 916173)):
            self.assertIsNone(client["http_status"])
            self.assertEqual(client["error"], "line_too_large")
            m = client["marks_ns"]
            self.assertEqual(set(m), {"start_ns", "headers_sent_ns", "finish_ns"})
            self.assertEqual(m["finish_ns"]-m["headers_sent_ns"], delay)

    def test_retained_interval(self):
        b = CASE["boundary"]
        self.assertTrue(b["same_process_and_boot"])
        self.assertIsNone(b["client_status"])
        self.assertEqual(b["B_lease_ns"] - b["cut_spacing_ns"], b["overlap_ns"])
        self.assertEqual(b["overlap_ns"], 53_313_052_097)
        self.assertEqual(b["body_authorizations"], 0)
        delta = CASE["recovery"]["A43"]["counter_delta"]
        for key in ("admitted", "completed", "refused"):
            self.assertEqual(b[key + "_increment"], delta[key])
        self.assertEqual(delta, dict(admitted=0, completed=0, refused=2, unknown=0))
        self.assertEqual(CASE["synthetic_accepts"],
                         dict(actual_spacing=0, one_ns_before=0, at_end=2, one_ns_after=2))

    def test_both_restored(self):
        self.assertEqual(set(CASE["recovery"]), {"A43", "B52"})
        for record in CASE["recovery"].values():
            times = record["from_cut_ns"]
            self.assertLess(times["armed"], 0)
            self.assertTrue(0 < times["access"] < times["restored"] < times["guard-post"])
            for key in ("protections", "return_ok", "retired", "armed_before_cut"):
                self.assertIs(record[key], True)
            self.assertEqual(record["guard_post"], "observed")
            self.assertEqual(record["access_http"], [200, 200, 401])
            self.assertEqual(record["verifier_http"], [200, 200, 401])
            self.assertEqual(record["stock_contexts"], 4)
            self.assertEqual(record["stock_management"], "running")
            self.assertEqual(record["C_ready"], "ready")
            self.assertEqual(record["counter_delta"]["unknown"], 0)
