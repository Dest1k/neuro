# SPDX-License-Identifier: MIT
"""Reproduce the difference between replaying output and protecting the report."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools.experiments.gb202.window238 import seal295
import test_delta291 as base


@unittest.skipUnless(base.B55 and base.KIT and os.environ.get("WINDOW238_B56"),
                     "private B55 and B56 archives")
class Locked(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        release = Path(os.environ["WINDOW238_B56"]) / "release"
        cls.inputs = tuple((release / (name + ".py")).read_text()
                           for name in ("worker25", "one", "job"))
        candidate = seal295.worker(*cls.inputs)
        cls.original = base.Delta()
        cls.original.setUpClass()
        env = dict(vars(cls.original.audit))
        base.extract(env, candidate, "refresh291")
        cls.strict = staticmethod(env["refresh291"])

    def test_locked_caller_only(self):
        for index, anchor in enumerate(("def still(", "with handoff:", "handoff=lock")):
            trial = list(self.inputs)
            self.assertIn(anchor, trial[index])
            trial[index] = trial[index].replace(anchor, "unexpected")
            with self.assertRaises(ValueError):
                seal295.worker(*trial)

    def test_report_drift_before_full_replay(self):
        old = self.original
        for field in ("epoch", "workers", "delivery", "both"):
            with self.subTest(field=field):
                report, now, point = old.cut(2)
                if field in ("epoch", "both"):
                    report["second"]["epoch"] += 1
                if field == "workers":
                    report["phases"][-1]["workers"]["2"]["last_tiles"] += 1
                if field in ("delivery", "both"):
                    report["deliveries"].append(dict(old.saved["deliveries"][0], perf_ns=now-1))
                self.assertIs(old.audit.refresh291(old.root, deepcopy(report), now, point, old.audit), False)
                old.reads.clear()
                saved = deepcopy(report)
                with self.assertRaisesRegex(ValueError, "changed locked handoff"):
                    self.strict(old.root, report, now, point, old.audit)
                self.assertEqual(old.reads, [])
                self.assertEqual(saved, report)

    def test_equal_output_on_valid_cuts_and_late_ack(self):
        old = self.original
        for epoch, pending, renewal in [(1, True, False), (2, False, False), (2, False, True)]:
            report, now, point = old.cut(epoch, pending=pending, renewal=renewal)
            expected = deepcopy(report)
            expected["phases"][-1]["last_ns"] = now
            old.audit._audit(old.root, expected)
            self.assertIs(self.strict(old.root, report, now, point, old.audit), not renewal)
            self.assertEqual(report, expected)

    def test_mixed_tail_does_not_hide_rewrite(self):
        old = self.original
        report, now, point = old.cut(2)
        old.raw["0"] += b"OTHER\n"
        old.raw["3"] = old.raw["3"][1:]
        with self.assertRaisesRegex(ValueError, "rewritten"):
            self.strict(old.root, report, now, point, old.audit)
