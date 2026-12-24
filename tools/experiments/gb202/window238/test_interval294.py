# SPDX-License-Identifier: MIT
"""Replay PAIR294 relative guest-clock offsets and cleanup evidence offline.

Each leg uses its own admission cutoff as zero. Cleanup stamps refer to the
last gateway sample of a check, not the time of service restoration.
"""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("interval294-relative.json").read_bytes())
B, A = DATA["B57"], DATA["A46"]


class Interval294(unittest.TestCase):
    def test_comparison(self):
        self.assertEqual(DATA["order"], "BA")
        self.assertEqual(set(DATA["checks"]), {
            "authority", "cache", "hardware", "operation", "order", "parallel",
            "signatures", "success", "unique_clients",
        })
        self.assertTrue(all(v is True for v in DATA["checks"].values()))

    def test_previous_end_before_issue(self):
        for leg, lease, calendar, cut in (
                (B, 406, 762_471_037_293, 779_607_575_673),
                (A, 334, 3_372_033_635, 19_884_601_812)):
            times = leg["interval_ns"]
            self.assertEqual(times["lease_ns"], lease * 10**9)
            self.assertEqual(times["calendar_margin_ns"], calendar)
            self.assertEqual(times["cut_margin_ns"], cut)
            self.assertTrue(0 < times["before_cut_ns"] < cut - calendar)
        # B56 had already expired. Only A46 needed an extra open-gate read.
        self.assertIs(B["interval_read"], False)
        self.assertIsNone(B["interval_ns"]["open_read_to_calendar_ns"])
        self.assertEqual(B["interval_ns"]["remaining_ns"], 0)
        self.assertIs(A["interval_read"], True)
        times = A["interval_ns"]
        self.assertEqual(times["open_read_to_calendar_ns"], 32_607_221_904)
        self.assertEqual(times["remaining_ns"], 29_235_188_269)
        self.assertEqual(times["remaining_ns"] + times["calendar_margin_ns"],
                         times["open_read_to_calendar_ns"])

    def test_launch_to_drain(self):
        for leg, admitted, completed, between, duration in (
                (B, 3, 2, 0, 6_387_561_823),
                (A, 2, 2, 1, 14_233_174_545)):
            growth = leg["open_delta"]
            self.assertEqual(growth, dict(admitted=admitted, completed=completed,
                                          active=admitted - completed, unknown=0))
            drain = leg["drain"]
            self.assertEqual(drain["active_launch"], growth["active"])
            self.assertEqual(drain["admitted_between"], between)
            self.assertEqual(drain["active_at_cut"], 1)
            self.assertEqual(drain["active_launch"] + between, drain["active_at_cut"])
            self.assertEqual(drain["completed_to_drain"], 1)
            self.assertEqual(drain["drain_from_cut_ns"], duration)
            for key in ("active_drained", "pending_at_cut", "pending_drained", "unknown_growth"):
                self.assertEqual(drain[key], 0)

    def test_independent_recovery(self):
        for leg, files, access, restored, mode in (
                (B, 61, 86_497_029_159, 145_657_913_444, "idle"),
                (A, 55, 19_497_488_048, 53_004_032_219, "delegated")):
            for key in ("armed_before_cut", "protections", "return_ok", "retired"):
                self.assertIs(leg[key], True)
            self.assertEqual(leg["guard_post"], "observed")
            self.assertEqual(leg["removed"], files)
            self.assertEqual(leg["access_http"], [200, 200, 401])
            self.assertEqual(leg["verifier_http"], [200, 200, 401])
            self.assertEqual(leg["stock_contexts"], 4)
            self.assertEqual(leg["stock_management"], "running")
            self.assertEqual(leg["stock_mode"], mode)
            self.assertIs(leg["compute_ready_at_restore"], mode == "idle")
            self.assertEqual(leg["C_ready"], "ready")
            marks, times = leg["from_cut_ns"], leg["interval_ns"]
            self.assertEqual((marks["access"], marks["restored"]), (access, restored))
            due = times["lease_ns"] - times["recovery_budget_ns"]
            self.assertTrue(marks["armed"] < -times["before_cut_ns"] < 0)
            self.assertTrue(0 < leg["drain"]["drain_from_cut_ns"] < access < restored)
            self.assertTrue(restored < marks["guard-post"] < due < times["lease_ns"])

    def test_cleanup_and_slot_release(self):
        for leg in (B, A):
            cleanup = leg["cleanup"]
            checks = cleanup["checks"]
            self.assertEqual([c["phase"] for c in checks if c["ok"]],
                             ["survey", "dispose", "verify"])
            self.assertEqual([c["removed"] for c in checks if c["removed"]], [leg["removed"]])
            prior = leg["from_cut_ns"]["guard-post"]
            present = True
            for check in checks:
                self.assertLess(prior, check["after_cut_ns"])
                prior = check["after_cut_ns"]
                if check["ok"] and check["frozen"]:
                    self.assertGreater(check["delegated_active"], 0)
                if check["removed"]:
                    self.assertEqual(check["phase"], "dispose")
                    self.assertIs(check["ok"], True)
                    present = False
                self.assertIs(check["present_after"], present)
            self.assertFalse(checks[-1]["frozen"])
            self.assertTrue(checks[-1]["ok"])
            self.assertEqual(cleanup["remaining"], 0)
            self.assertIs(cleanup["slot_released"], True)
        self.assertEqual(len(A["cleanup"]["checks"]), 3)
        self.assertIs(B["cleanup"]["worker_restored"], True)
        self.assertEqual(B["cleanup"]["worker_removed"], 56)
        self.assertEqual(B["cleanup"]["worker_remaining"], 0)

    def test_block1_before_and_after_removal(self):
        cleanup = B["cleanup"]
        _, refused, removed, unconfirmed, verified = cleanup["checks"]
        for phase, failed, success in (("dispose", refused, removed),
                                       ("verify", unconfirmed, verified)):
            self.assertEqual(failed["phase"], phase)
            self.assertIs(failed["ok"], False)
            self.assertEqual(failed["failure"], "observe_stock")
            self.assertEqual(failed["removed"], 0)
            self.assertEqual(failed["samples"], 10)
            self.assertIs(failed["frozen"], True)
            self.assertEqual((failed["active_before"], failed["active_after"]), (1, 0))
            self.assertIs(failed["present_after"], phase == "dispose")
            # Each later check followed three consecutive idle, unfrozen samples.
            a, b, c = cleanup[phase + "_free_samples_ns"]
            self.assertTrue(failed["after_cut_ns"] < a < b < c < success["after_cut_ns"])
            self.assertIs(success["frozen"], False)
            self.assertIs(success["ok"], True)

    def test_aggregate_decode(self):
        # Request-seconds are summed across both streams. No token ITL is inferred.
        for leg, expected in ((B, 291.496157560), (A, 284.385583727)):
            self.assertEqual((leg["generation_tokens"], leg["requests"]), (384, 2))
            intervals = leg["generation_tokens"] - leg["requests"]
            self.assertAlmostEqual(intervals / leg["decode_request_seconds_sum"], expected, places=9)


if __name__ == "__main__":
    unittest.main()
