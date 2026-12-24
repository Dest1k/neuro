# SPDX-License-Identifier: MIT
"""Reconcile both launch ages, open intervals and recovery using separate clocks."""
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import entry308
from tools.experiments.gb202.window238.offcpu import offcpu


DATA = json.loads(Path(__file__).with_name("interval318-relative.json").read_bytes())
LEGS = ("A52", "B63")


class Interval318(unittest.TestCase):
    def test_comparison(self):
        self.assertEqual((DATA["order"], DATA["unit"]), ("AB", "ns"))
        self.assertEqual(DATA["checks"], dict.fromkeys(
            "authority cache hardware operation order parallel signatures success unique_clients".split(), True))

    def test_clock_boundaries(self):
        for leg, expected in zip(LEGS, [(3185372842, 3896935125, 3941138701, 21993079),
                                        (3012005555, 3727925447, 3774467140, 21197276)], strict=True):
            row = DATA[leg]
            guest, sender = row["guest_from_ready"], row["sender"]
            rows = tuple(map(tuple, guest["samples"]))
            self.assertEqual(len(offcpu(rows)), 6)
            self.assertEqual((rows[0][0], guest["record"], guest["reply"], sender["gap"]), expected)
            self.assertTrue(0 < rows[0][0] <= rows[-1][2] <= guest["record"] < guest["reply"] < 6_000_000_000)
            self.assertTrue(all(x > 0 for x in sender.values()))

    def test_open_wait_and_recovery(self):
        for leg, previous, source, wait in (("A52", "a51", "a50", 0), ("B63", "a52", "a52", 81742006878)):
            row = DATA[leg]
            span, marks = row["interval"], row["from_cut_ns"]
            self.assertEqual((span["prior"], span["interval_source"], span["remaining_ns"]),
                             (previous, source, wait))
            self.assertEqual(span["interval_read"], bool(wait))
            if wait:
                self.assertEqual(span["open_read_to_calendar_ns"] - wait, span["calendar_margin_ns"])
            self.assertTrue(0 < span["calendar_margin_ns"] < span["cut_margin_ns"])
            self.assertTrue(row["armed_before_cut"] and marks["armed"] < marks["guard-ready"] < 0)
            stages = "guard-checked notice drained held settled released access restored guard-post".split()
            timeline = [0, *(marks[k] for k in stages), row["guard_due_from_cut_ns"]]
            self.assertTrue(all(b > a for a, b in zip(timeline, timeline[1:])))
            self.assertEqual(row["guard_due_from_cut_ns"] + span["recovery_budget_ns"],
                             span["lease_ns"])
            self.assertEqual(row["drain"]["drain_from_cut_ns"], marks["drained"])
            self.assertFalse(any(v for k, v in row["drain"].items() if k != "drain_from_cut_ns"))
            self.assertEqual(row["notice_http"], [503, 401])
            for key in ("access_http", "verifier_http"):
                self.assertEqual(row[key], [200, 200, 401])
            self.assertEqual((row["delivery"], row["confirmed_exits"], row["delivery_unknown"]), (2, 2, False))
            self.assertEqual((row["C_ready"], row["stock_contexts"], row["stock_management"]),
                             ("ready", 4, "running"))
            self.assertTrue(row["retired"] and row["protections"])
            self.assertEqual(row["removed"], 55 if leg == "A52" else 61)

    @unittest.skipUnless("WINDOW238_PAIR318" in os.environ, "private launch archive")
    def test_original_clocks(self):
        root = Path(os.environ["WINDOW238_PAIR318"])
        raw = (root / "relative.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "e7b9547b81ea0aa555d7fd7fd16b09b3b46d582fdf83058fd29d4cb6a01370bc")
        report = json.loads(raw)
        self.assertEqual(report["review26"], DATA["checks"])
        for leg in LEGS:
            directory = root.parent / leg.lower()
            ready = json.loads((directory / "issue/ready.json").read_bytes())["data"]
            record = json.loads((directory / "preserved/launch-bound.json").read_bytes())
            timing = report[leg]["timing"]
            self.assertEqual(json.loads(json.dumps(entry308.analyze(ready, record))), timing["guest"])
            start, cpu = ready["at"], record["entry308"][1]
            samples = [[a-start, b-cpu, c-start] for a, b, c in [record["entry308"], *record["clock306"]]]
            self.assertEqual(DATA[leg]["guest_from_ready"], dict(samples=samples,
                             record=record["t"][1]-start, reply=timing["launch_reply_age_ns"]))
            first, last = timing["sender"]["calls"]
            self.assertEqual(DATA[leg]["sender"], dict(ready=first["end_ns"]-first["begin_ns"],
                             gap=last["begin_ns"]-first["end_ns"], launch=last["end_ns"]-last["begin_ns"]))
            for key, value in DATA[leg]["from_cut_ns"].items():
                self.assertEqual(report[leg]["events_ns"][key], value)
