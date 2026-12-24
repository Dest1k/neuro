# SPDX-License-Identifier: MIT
import sys
import unittest
from dataclasses import replace
from pathlib import Path

GB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(GB.parents[2]), str(GB / "live19")]
from tools.experiments.gb202.decode359.reserve367 import NS, stopped_c_schedule
from tools.experiments.gb202.window238.pair249 import schedule

# Synthetic bounds only. The December 18 summary has no API-ready timestamp.
CASE = dict(fence_ns=NS, clear_ns=10*NS, start_to_api_ns=1300*NS,
            check_reply_ns=5*NS, margin_ns=60*NS + 1)
LATE = 1_250_000_000


class StoppedC(unittest.TestCase):
    def test_warm_controls_cannot_cover_historical_start(self):
        for leg in ("A", "B"):
            t = schedule(leg)
            self.assertEqual(t.total_s - t.alarm_s, 214)
            self.assertEqual(t.reserve_ns, 214*NS - LATE)
            self.assertLess(t.reserve_ns, 1226*NS)
            self.assertEqual((t.stages["released"] - t.alarm_s)*NS - LATE,
                             42_750_000_000)

    def test_forward_load_cannot_pay_for_recovery(self):
        t = schedule("B")
        forward = replace(t, load_s=1300, compile_s=500)
        self.assertEqual(forward.reserve_ns, t.reserve_ns)
        new = stopped_c_schedule(forward, **CASE)
        self.assertEqual(new.rollback_s, 1377)
        self.assertEqual(new.alarm_s, forward.alarm_s)
        delta = new.rollback_s - forward.rollback_s
        self.assertEqual(new.reserve_ns, forward.reserve_ns + delta*NS)
        for key in ("released", "unhold", "stock", "report"):
            self.assertEqual(new.stages[key], forward.stages[key] + delta)
        self.assertLess(new.alarm_s*NS + LATE + sum(CASE.values()),
                        new.stages["released"]*NS)

    def test_existing_larger_reserve_is_preserved(self):
        t = replace(schedule("A"), rollback_s=2400)
        self.assertEqual(stopped_c_schedule(t, **CASE), t)

    def test_no_default_for_unknown_stage(self):
        for key in CASE:
            for bad in (None, False, True, 0, -1, 0.5):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    stopped_c_schedule(schedule("A"), **dict(CASE, **{key: bad}))

    def test_timer_readback_and_last_valid_ns(self):
        new = stopped_c_schedule(schedule("A"), **CASE)
        cut = 10*NS
        p = new.plan(operation="fixture", generation=3, cut_ns=cut)
        due = cut + new.alarm_s*NS + LATE
        args = dict(operation="fixture", generation=3, requested_due_ns=due,
                    confirmed_ns=cut-1, independent=True)
        p.arm(**args, timer_due_ns=due)
        with self.assertRaises(ValueError):
            p.arm(**args, timer_due_ns=due+1)
        with self.assertRaises(ValueError):
            p.arm(**dict(args, requested_due_ns=due+1), timer_due_ns=due+1)


if __name__ == "__main__":
    unittest.main()
