# SPDX-License-Identifier: MIT
"""POLL301. Guest CLOCK_BOOTTIME offsets from each leg's own admission cut."""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("interval301-relative.json").read_bytes())
B, A = DATA["B59"], DATA["A48"]


class Interval301(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(DATA["order"], "BA")
        self.assertEqual(set(DATA["checks"]), {
            "authority", "cache", "hardware", "operation", "order", "parallel",
            "signatures", "success", "unique_clients",
        })
        self.assertTrue(all(v is True for v in DATA["checks"].values()))
        for leg, prior, seconds in ((B, "b58", 406), (A, "b59", 334)):
            w = leg["interval"]
            self.assertEqual(w["prior"], prior)
            self.assertIs(w["interval_read"], True)
            self.assertTrue(0 < w["calendar_margin_ns"] < w["cut_margin_ns"])
            self.assertEqual(w["lease_ns"], seconds * 10**9)
            self.assertGreater(w["recovery_budget_ns"], 0)
            self.assertEqual(w["lease_ns"] - leg["guard_due_from_cut_ns"],
                             w["recovery_budget_ns"])
            self.assertEqual(w["remaining_ns"], max(
                0, w["open_read_to_calendar_ns"] - w["calendar_margin_ns"]))
        self.assertEqual(B["interval"]["remaining_ns"], 0)
        self.assertEqual(A["interval"]["remaining_ns"], 29_256_695_414)
        self.assertEqual(A["interval"]["calendar_margin_ns"], 3_251_236_875)

    def test_drain(self):
        for leg in (B, A):
            drain = leg["drain"]
            self.assertEqual(drain["drain_from_cut_ns"], leg["from_cut_ns"]["drained"])
            self.assertEqual((drain["active_launch"], drain["admitted_between"],
                              drain["active_at_cut"], drain["completed_to_drain"]), (1, 1, 1, 2))
            for name in ("active_drained", "pending_at_cut", "pending_drained", "unknown_growth"):
                self.assertEqual(drain[name], 0)
            self.assertEqual((leg["delivery"], leg["confirmed_exits"]), (2, 2))
            self.assertIs(leg["delivery_unknown"], False)

    def test_reopening_and_verification(self):
        # success.json carries both gateway samples. The transition lies between
        # sealed.at and opened.at. The success record itself was written later.
        # released marks cleanup of access restrictions. access follows health().
        # restored records the subsequent verification of stock miner management.
        for leg, opened, access, lag, restored in (
                (B, 86_476_932_163, 86_581_589_743, 104_657_580, 106_581_087_319),
                (A, 11_472_291_762, 11_572_519_551, 100_227_789, 31_365_493_582)):
            ns = leg["from_cut_ns"]
            self.assertTrue(ns["armed"] < ns["guard-ready"] < 0 < ns["drained"] < ns["baseline"])
            self.assertEqual((ns["opened"], ns["access"], ns["restored"]), (opened, access, restored))
            self.assertEqual(ns["access"] - ns["opened"], lag)
            self.assertTrue(ns["baseline"] < ns["sealed"] < opened < ns["released"] < access)
            self.assertTrue(ns["released"] < ns["success"] < access < restored)
            self.assertTrue(restored < ns["guard-result"] < ns["guard-post"] < leg["guard_due_from_cut_ns"])
            for name in ("armed_before_cut", "protections", "return_ok", "retired"):
                self.assertIs(leg[name], True)
            self.assertEqual((leg["guard_post"], leg["C_ready"]), ("observed", "ready"))
            self.assertEqual(leg["notice_http"], [503, 401])
            for name in ("access_http", "verifier_http"):
                self.assertEqual(leg[name], [200, 200, 401])
            self.assertEqual((leg["stock_contexts"], leg["stock_management"], leg["stock_mode"]),
                             (4, "running", "idle"))

    def test_cleanup(self):
        for leg, removed in ((B, 61), (A, 55)):
            cleanup = leg["cleanup"]
            self.assertIs(cleanup["slot_released"], True)
            self.assertEqual(cleanup["remaining"], 0)
            self.assertEqual(leg["removed"], removed)
            self.assertEqual(cleanup["steps"], [
                dict(ok=True, disposed=False, removed=0, missing=False),
                dict(ok=True, disposed=True, removed=removed, missing=False),
                dict(ok=True, disposed=False, removed=0, missing=True),
            ])


if __name__ == "__main__":
    unittest.main()
