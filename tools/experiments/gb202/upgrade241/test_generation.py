# SPDX-License-Identifier: MIT
"""Synthetic generation checks. Private job texts are only parsed."""

import ast
from copy import deepcopy
import os
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


GEN = runpy.run_path(str(Path(__file__).with_name("generation.py")))
JOB = os.getenv("UPGRADE241_G02_JOB")


def status19(s):
    assert s["healthy"]
    return s["runtime"], s["miner"], s["miner_paused"], len(s["active"]), len(s["queued"])


def status64(s, mode):
    assert s["srb_state"] == mode and not s["active"] and not s["queued"]
    if mode == "paused":
        assert s["miner_pause_mode"] == "freeze" and 0 < s["idle_remaining"] <= 10
    return [s["runtime"], s["miner"], s["idle"]]


class Generation(unittest.TestCase):
    def setUp(self):
        self.start = dict(runtime=3, miner=7, stock=103, birth=15)
        self.running = dict(runtime=3, miner=8, idle=22, miner_paused=False, healthy=True,
                            srb_state="running", active=[], queued=[])
        self.paused = dict(self.running, miner=7, miner_paused=True, srb_state="paused",
                           idle_remaining=1.2, miner_pause_mode="freeze")
        self.group = [12, 34]
        self.detail = dict(observed=[3, 8, 22, 0], identity=self.group, final=0,
                           last=dict(identity=self.group, final=0))
        self.events = {
            "startup": self.start, "cut": dict(t=[0, 10]),
            "idle-boundary": dict(t=[0, 11], detail=deepcopy(self.detail)),
            "idle-before": dict(t=[0, 12], detail=deepcopy(self.detail)),
            "group-release": dict(t=[0, 13], expected_generation=[3, 8, 22], frozen=[3, 7, 22]),
        }

        def group64(probe):
            probe["final"] = 1
            return self.group

        self.ns = dict(status19=status19, status64=status64, group64=group64,
                       stock19=lambda: (103, 15), ac=SimpleNamespace(status=lambda: self.running),
                       clear26=Mock(), demand=Mock(), expected={"group_end": self.group},
                       readrec=self.events.__getitem__, have=self.events.__contains__)
        exec(GEN["_CHECKS"], self.ns)

    def test_idle_armed_freeze_only(self):
        freeze = self.ns["frozen241"]
        self.assertEqual(freeze(self.paused), [3, 7, 22])
        for sample in (self.running, dict(self.paused, active=[1]), dict(self.paused, queued=[1]),
                       dict(self.paused, idle_remaining=None)):
            self.assertIsNone(freeze(sample))
        for edit in (dict(healthy=False), dict(miner_pause_mode="hot"), dict(idle_remaining=0)):
            with self.assertRaises(AssertionError):
                freeze(dict(self.paused, **edit))
        for value in (0, None):
            self.ns["group64"] = lambda probe: probe.update(final=value) or self.group
            self.assertIsNone(freeze(self.paused))

    def test_stable_and_single_thaw(self):
        for miner in (7, 8):
            self.running["miner"] = miner
            release = self.events["group-release"]
            release["expected_generation"][1] = miner
            release["frozen"] = None if miner == 7 else self.ns["frozen241"](self.paused)
            for key in ("idle-boundary", "idle-before"):
                self.events[key]["detail"]["observed"][1] = miner
            self.ns["before_halt241"]([3, miner, 22])
            self.events["halt"] = {}
            self.ns["ready_stock241"](self.start, False)
            self.assertEqual(self.ns["generation241"](self.start), (3, miner))
            self.events.pop("halt")

    def test_missing_or_unproven_thaw(self):
        check = self.ns["generation241"]
        release = self.events["group-release"]
        for frozen in (None, [3, 7, 23], [4, 7, 22], [3, 6, 22]):
            release["frozen"] = frozen
            with self.assertRaises(AssertionError):
                check(self.start)
        release["frozen"] = [3, 7, 22]
        for target in ([3, 6, 22], [3, 9, 22], [4, 8, 22], [3, 8, True]):
            release["expected_generation"] = target
            with self.assertRaises(AssertionError):
                check(self.start)
        del self.events["group-release"]
        self.assertEqual(check(self.start), (3, 7))
        self.events["halt"] = {}
        with self.assertRaises(AssertionError):
            check(self.start)

    def test_reject_drift_before_stop(self):
        check = self.ns["before_halt241"]
        for attr in ("runtime", "miner", "idle"):
            self.running[attr] += 1
            with self.assertRaises(AssertionError):
                check([3, 8, 22])
            self.running[attr] -= 1
        boundary = self.events["idle-boundary"]
        for edit in (dict(identity=[2, 3]), dict(final=1), dict(observed=[3, 8, 23, 0])):
            boundary["detail"] = self.detail | edit
            with self.assertRaises(AssertionError):
                check([3, 8, 22])
        boundary["detail"] = self.detail
        self.ns["stock19"] = lambda: (103, 16)
        with self.assertRaises(AssertionError):
            check([3, 8, 22])

    def test_recovery_keeps_live_guards(self):
        ready = self.ns["ready_stock241"]
        self.events["halt"] = {}
        self.running["miner"] = 9
        with self.assertRaises(AssertionError):
            ready(self.start, False)
        ready(self.start, True)
        self.ns["clear26"].assert_called_once()
        for edit in (dict(healthy=False), dict(runtime=5), dict(miner_paused=True), dict(active=[1])):
            self.ns["ac"].status = lambda: self.running | edit
            with self.assertRaises(AssertionError):
                ready(self.start, True)
        self.ns["ac"].status = Mock(side_effect=[self.running, dict(self.running, miner=10)])
        with self.assertRaises(AssertionError):
            ready(self.start, True)

    def test_unverified_source(self):
        for job in ("", "pass", None, b"source"):
            with self.assertRaises(ValueError):
                GEN["adapt"](job)

    @unittest.skipUnless(JOB, "provide UPGRADE241_G02_JOB")
    def test_pinned_job(self):
        source = Path(JOB).read_bytes().decode()
        result = GEN["adapt"](source)
        with self.assertRaises(ValueError):
            GEN["adapt"](result)
        def functions(text):
            return {f.name: ast.get_source_segment(text, f) for f in ast.parse(text).body
                    if isinstance(f, ast.FunctionDef) and f.name in (
                        "resources58", "confirm58", "check_open19", "post19", "compare19",
                        "settled19", "transaction", "ready241", "restored241", "drain_legacy")}
        old, new = functions(source), functions(result)
        for name in ("check_open19", "post19", "compare19", "settled19"):
            self.assertTrue(new[name] == old[name])
        for name in ("resources58", "confirm58"):
            self.assertTrue("generation241(start)" in new[name])
        self.assertTrue("ready_stock241(start,recovering)" in new["ready241"])
        self.assertTrue("ready241(changed,recovering=True)" in new["restored241"])
        self.assertTrue("frozen=frozen241(a) or frozen" in new["drain_legacy"])
        txn = new["transaction"]
        order = [txn.index(s) for s in ("first=drain_legacy(epoch)", "vacant('pre-stop',first)",
                                         "before_halt241(first)", "rec('halt',", "ctl('stop',unit",
                                         "ready241(True)", "rec('committed',", "open53()")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
