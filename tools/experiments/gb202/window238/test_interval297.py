# SPDX-License-Identifier: MIT
"""Each leg has a separate zero at its own admission cut."""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("interval297-relative.json").read_bytes())
A, B = DATA["A47"], DATA["B58"]


class Interval297(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(DATA["order"], "AB")
        self.assertEqual(set(DATA["checks"]), {
            "authority", "cache", "hardware", "operation", "order", "parallel",
            "signatures", "success", "unique_clients",
        })
        self.assertTrue(all(v is True for v in DATA["checks"].values()))
        for leg, prior, seconds in ((A, "a46", 334), (B, "a47", 406)):
            w = leg["interval"]
            self.assertEqual(w["prior"], prior)
            self.assertIs(w["interval_read"], True)
            self.assertTrue(0 < w["calendar_margin_ns"] < w["cut_margin_ns"])
            self.assertEqual(w["lease_ns"], seconds * 10**9)
            self.assertGreater(w["recovery_budget_ns"], 0)
            self.assertEqual(w["remaining_ns"], max(
                0, w["open_read_to_calendar_ns"] - w["calendar_margin_ns"]))
        self.assertEqual(A["interval"]["remaining_ns"], 0)
        self.assertEqual(B["interval"]["remaining_ns"], 119_711_460_174)
        self.assertEqual(B["interval"]["calendar_margin_ns"], 4_190_050_645)

    def test_recovery(self):
        for leg, access, restored, removed in (
                (A, 7_776_022_138, 41_722_464_828, 55),
                (B, 82_046_690_380, 101_906_004_652, 61)):
            ns = leg["from_cut_ns"]
            self.assertTrue(ns["armed"] < ns["guard-ready"] < 0 < ns["drained"] < ns["baseline"] < access)
            self.assertEqual((ns["access"], ns["restored"]), (access, restored))
            self.assertTrue(access < restored < ns["guard-post"] < leg["guard_due_from_cut_ns"])
            for name in ("armed_before_cut", "protections", "return_ok", "retired"):
                self.assertIs(leg[name], True)
            self.assertEqual((leg["guard_post"], leg["C_ready"]), ("observed", "ready"))
            self.assertEqual(leg["notice_http"], [503, 401])
            for name in ("access_http", "verifier_http"):
                self.assertEqual(leg[name], [200, 200, 401])
            self.assertEqual((leg["stock_contexts"], leg["stock_management"]), (4, "running"))
            self.assertEqual((leg["delivery"], leg["confirmed_exits"]), (2, 2))
            self.assertIs(leg["delivery_unknown"], False)
            for name in ("active_at_cut", "active_drained", "active_launch", "pending_at_cut",
                         "pending_drained", "unknown_growth"):
                self.assertEqual(leg["drain"][name], 0)
            cleanup = leg["cleanup"]
            self.assertTrue(cleanup["slot_released"] and cleanup["remaining"] == 0)
            survey, dispose, verify = cleanup["steps"]
            self.assertTrue(all(row["ok"] for row in cleanup["steps"]))
            self.assertEqual([row["disposed"] for row in cleanup["steps"]], [False, True, False])
            self.assertFalse(survey["missing"])
            self.assertEqual((dispose["removed"], leg["removed"]), (removed, removed))
            self.assertTrue(verify["missing"])
