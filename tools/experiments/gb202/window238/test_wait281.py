# SPDX-License-Identifier: MIT
"""Open-service delay. No clock reads, transport, waiting or real ledger."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import interval281 as step


class Window(unittest.TestCase):
    def setUp(self):
        self.old = Path("trial/b")
        self.cfg = dict(PROXY=7, APPGEN="g", boot="b", instance="i",
                        last_seen={"at":18}, floor={"revision":6, "at":17})
        self.baseline = dict(pid=7, generation="g", revision=5, interval=[10, 190], at=11)
        self.sample = dict(begin=19, end=28, boot="b", instance="i")

    def test_guest_time(self):
        end = step._expiry281(self.baseline, self.cfg)
        self.assertEqual(step._remaining281(self.sample, self.cfg, end), 162)
        for kw in (dict(boot="a"), dict(instance="a"), dict(begin=3), dict(end=19),
                   dict(begin=True), dict(end=5_000_000_019)):
            with self.assertRaises(ValueError):
                step._remaining281(dict(self.sample, **kw), self.cfg, end)
        for kw in (dict(interval=[8,10]), dict(revision=6), dict(generation="other"), dict(pid=9)):
            with self.assertRaises(ValueError):
                step._expiry281(dict(self.baseline, **kw), self.cfg)

    def test_pre_spend_is_independent(self):
        with patch.object(step,"_prior281",return_value=190):
            for start in [189,190,191]:
                sample = dict(self.sample,begin=start,end=195)
                if start<190:
                    with self.assertRaises(ValueError):
                        step._calendar281(self.old, self.cfg, sample)
                else:
                    step._calendar281(self.old, self.cfg, sample)

    def test_open_delay(self):
        for end, delay, probes in [(15,None,0),(24,None,1),(190,162/1e9,1)]:
            times, probe = Mock(), Mock(return_value=self.sample)
            bind = dict(prior_ledger="pin",prior_operator="pin")
            env = dict(new_open=Mock(return_value=self.old), ledger="ledger",op="op",
                       sha=lambda _: "pin",submit26=probe,time=times,
                       load_release=lambda _: (bind,{"calendar_code":lambda cfg:"sample"},
                                               SimpleNamespace(cfg=self.cfg),None))
            with patch.multiple(step,create=True,**env), patch.object(step,"_prior281",return_value=end):
                step._open281(Path("fixture281"))
                self.assertEqual(probe.call_count, probes)
                self.assertEqual(env["new_open"].call_count, 2)
                if delay is None:
                    times.sleep.assert_not_called()
                else:
                    times.sleep.assert_called_once_with(delay)
                env["new_open"].side_effect = [self.old,Path("changed")]
                with self.assertRaises(ValueError):
                    step._open281(Path("fixture281"))

    def test_failure_does_not_repeat_or_reissue(self):
        probe, times = Mock(side_effect=RuntimeError("unconfirmed")), Mock()
        env = dict(new_open=lambda:self.old,ledger="ledger",op="op",
                   sha=lambda _: "pin",submit26=probe,time=times,
                   load_release=lambda _: (dict(prior_ledger="pin",prior_operator="pin"),
                                           {"calendar_code":lambda cfg:"sample"},
                                           SimpleNamespace(cfg=self.cfg),None))
        with patch.multiple(step,create=True,**env), patch.object(step,"_prior281",return_value=190):
            with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                step._open281(Path("fixture281"))
            probe.assert_called_once()
            times.sleep.assert_not_called()
