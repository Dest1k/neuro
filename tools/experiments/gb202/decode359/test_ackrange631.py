# SPDX-License-Identifier: MIT
"""CPU regressions for the four-rank yield projection."""
from copy import deepcopy
import unittest

from tools.experiments.gb202.decode359.ackrange631 import analyze_revoke_pulse

REVOKE = 1_000


def cards():
    return {str(i): dict(exit=0, drained=True, barrier=True, reset_ns=1500, release_ns=1800,
                         timings=dict(hold_ns=1100, hold_end_ns=1400, seen_ns=1200,
                                      ack_ns=1250+i, done_ns=(0, 900, 1000, 1150)[i]))
            for i in range(4)}


class TestYield(unittest.TestCase):
    def test_completion_and_early_ack(self):
        rows = cards()
        before = deepcopy(rows)
        report = analyze_revoke_pulse(REVOKE, rows)
        self.assertEqual(rows, before)
        self.assertEqual([x["completion_wait_ns"] for x in report["cards"].values()],
                         [None, 0, 0, 150])
        self.assertEqual(report["maximum"]["write_interval_ns"], 300)
        self.assertEqual(report["maximum"]["seen_delay_ns"], 100)
        self.assertEqual(report["maximum"]["revoke_to_ack_ns"], 253)
        self.assertEqual(report["margins"]["ack"]["worst_card"], "3")

    def test_no_compute(self):
        rows = cards()
        for row in rows.values():
            row["timings"]["done_ns"] = 0
        self.assertIsNone(analyze_revoke_pulse(REVOKE, rows)["maximum"]["completion_wait_ns"])

    def test_slow_dispatch_is_in_ack_budget(self):
        rows = cards()
        r = rows["2"]
        r["timings"].update(hold_ns=5_000_987, hold_end_ns=5_001_020,
                            seen_ns=5_000_999, ack_ns=5_001_001)
        r.update(reset_ns=6_000_000, release_ns=306_000_000)
        out = analyze_revoke_pulse(REVOKE, rows)
        self.assertEqual(out["cards"]["2"]["ack_delay_ns"], 2)
        self.assertEqual(out["margins"]["ack"]["worst_margin_ns"], -1)
        self.assertTrue(out["margins"]["de"]["within_budget"])
        self.assertEqual(out["margins"]["de"]["worst_margin_ns"], 0)

    def test_independent_release_deadline(self):
        rows = cards()
        rows["1"]["release_ns"] += 300_000_000
        self.assertEqual(analyze_revoke_pulse(REVOKE, rows)["margins"]["de"]["worst_margin_ns"], -300)

    def test_incomplete_or_inconsistent(self):
        for edit in (lambda r: r.pop("1"), lambda r: r.update({"4": r["1"]}),
                     lambda r: r["0"].update(exit=False), lambda r: r["2"].update(drained=False),
                     lambda r: r["1"].update(barrier=1), lambda r: r["0"].update(reset_ns=1240),
                     lambda r: r["0"].update(tiles=1), lambda r: r["2"]["timings"].pop("ack_ns"),
                     lambda r: r["1"]["timings"].update(hold_ns=999),
                     lambda r: r["1"]["timings"].update(revoke_to_ack_ns=1),
                     lambda r: r["3"]["timings"].update(done_ns=1201),
                     lambda r: r["2"]["timings"].update(seen_ns=True)):
            rows = cards()
            edit(rows)
            with self.assertRaises(ValueError):
                analyze_revoke_pulse(REVOKE, rows)
