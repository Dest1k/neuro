# SPDX-License-Identifier: MIT
"""Check PAIR285 guest-clock offsets and aggregate counters without live data."""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("interval285-relative.json").read_bytes())
A, B = DATA["A45"], DATA["B54"]


class Interval285(unittest.TestCase):
    def test_comparison(self):
        self.assertEqual(DATA["order"], "AB")
        self.assertEqual(set(DATA["checks"]), {
            "authority", "cache", "hardware", "operation", "order", "parallel",
            "signatures", "success", "unique_clients",
        })
        self.assertTrue(all(v is True for v in DATA["checks"].values()))

    def test_previous_end_before_issue(self):
        for leg, lease, read_to_calendar, calendar, cut in (
                (A, 334, 3_283_976_217, 241_893_340_919, 257_841_825_670),
                (B, 406, 102_083_255_288, 4_284_342_165, 19_821_659_888)):
            times = leg["interval_ns"]
            self.assertEqual(times["lease_ns"], lease * 1_000_000_000)
            self.assertEqual(times["open_read_to_calendar_ns"], read_to_calendar)
            self.assertEqual(times["calendar_margin_ns"], calendar)
            self.assertEqual(times["cut_margin_ns"], cut)
            self.assertEqual(times["remaining_ns"], max(0, read_to_calendar - calendar))
            self.assertTrue(0 < times["before_cut_ns"] < cut - calendar)
            self.assertGreaterEqual(calendar, 0)
        self.assertEqual(A["interval_ns"]["remaining_ns"], 0)
        self.assertEqual(B["interval_ns"]["remaining_ns"], 97_798_913_123)

    def test_launch_to_drain(self):
        self.assertEqual(A["open_delta"], dict(admitted=4, completed=4, active=0, unknown=0))
        self.assertEqual(B["open_delta"], dict(admitted=4, completed=3, active=1, unknown=0))
        for leg, initial, at_cut, admitted, completed, drain_time in (
                (A, 1, 0, 0, 1, 5_734_211_459),
                (B, 0, 1, 1, 2, 9_017_705_093)):
            growth = leg["open_delta"]
            self.assertEqual(growth["admitted"] - growth["completed"] - growth["unknown"],
                             growth["active"])
            drain = leg["drain"]
            self.assertEqual(drain["active_launch"], initial + growth["active"])
            self.assertEqual(drain["active_at_cut"], at_cut)
            self.assertEqual(drain["admitted_between"], admitted)
            self.assertEqual(drain["completed_to_drain"], completed)
            self.assertEqual(drain["drain_from_cut_ns"], drain_time)
            for k in ("active_drained", "pending_at_cut", "pending_drained", "unknown_growth"):
                self.assertEqual(drain[k], 0)
            # Counts from launch include completions before the first closed snapshot.
            completed_before_cut = drain["active_launch"] + admitted - at_cut
            self.assertEqual(completed_before_cut, 1)
            self.assertEqual(completed - completed_before_cut, at_cut)

    def test_independent_recovery(self):
        for leg, files, access, restored in (
                (A, 55, 10_913_783_009, 35_074_015_261),
                (B, 61, 89_288_607_462, 109_413_704_048)):
            for k in ("armed_before_cut", "protections", "return_ok", "retired"):
                self.assertIs(leg[k], True)
            self.assertEqual(leg["guard_post"], "observed")
            self.assertEqual(leg["removed"], files)
            self.assertEqual(leg["access_http"], [200, 200, 401])
            self.assertEqual(leg["verifier_http"], [200, 200, 401])
            self.assertEqual(leg["stock_contexts"], 4)
            self.assertEqual(leg["stock_management"], "running")
            self.assertEqual(leg["C_ready"], "ready")
            marks = leg["from_cut_ns"]
            self.assertEqual((marks["access"], marks["restored"]), (access, restored))
            t = leg["interval_ns"]
            due = t["lease_ns"] - t["recovery_budget_ns"]
            self.assertTrue(marks["armed"] < -t["before_cut_ns"] < 0)
            self.assertTrue(0 < leg["drain"]["drain_from_cut_ns"] < access < restored)
            self.assertTrue(restored < marks["guard-post"] < due < t["lease_ns"])

    def test_aggregate_decode(self):
        # Summed per-request intervals. No individual token timings are inferred.
        for leg, expected in ((A, 305.840672394), (B, 303.131405749)):
            self.assertEqual((leg["generation_tokens"], leg["requests"]), (384, 2))
            intervals = leg["generation_tokens"] - leg["requests"]
            self.assertAlmostEqual(intervals / leg["decode_request_seconds_sum"], expected, places=9)


if __name__ == "__main__":
    unittest.main()
