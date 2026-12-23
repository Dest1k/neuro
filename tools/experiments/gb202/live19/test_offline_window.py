# SPDX-License-Identifier: MIT
"""Request isolation, exit evidence and conditional release of the GPU."""
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline_window as window


def engine():
    return dict(generation_tokens_total="70", prompt_tokens_total="41",
                e2e_request_latency_seconds_count="3", request_generation_tokens_count="3")


def sample(widths=(1, 2)):
    def arm(n):
        return dict(width=n, held={"count": 2}, scan_wall_ns=2, timed_ns=3)
    result = dict(widths=list(widths), launched=True, group_empty=True, released=True,
                  observed=2, pid=2, ppid=1, start_ns=20, end_ns=40,
                  hardware=dict(released=True, absent=True, pid=2),
                  journals=dict(template="t", first="a", second="b"),
                  rc=0, status="ok", report=dict(backend="sm120", first=arm(widths[0]), second=arm(widths[1])))
    return dict(spent=dict(clients=[], widths=list(widths)), probe=dict(result=result),
                baseline=dict(engine=engine()), settled=dict(engine=engine()))


class OfflineWindow(unittest.TestCase):
    def test_idle_only(self):
        old = engine()
        window.verify_quiet(old, dict(old, prompt_tokens_total="41.0"))
        for key in old:
            for new in ("100", "0", "NaN", "Infinity"):
                with self.assertRaises(ValueError):
                    window.verify_quiet(old, dict(old, **{key: new}))
        with self.assertRaises(ValueError):
            window.verify_quiet(old, {})

    def test_complete(self):
        self.assertTrue(window.check_result(sample(), (1, 2)))
        with self.assertRaises(AssertionError):
            window.check_result(sample(), (2, 1))

    def test_wide_order_binding(self):
        for widths in ((1, 8), (8, 1), (1, 16), (16, 1)):
            rows = sample(widths)
            self.assertTrue(window.check_result(rows, widths))
            with self.assertRaises(AssertionError):
                window.check_result(rows, widths[::-1])
            rows["probe"]["result"]["report"]["first"]["width"] = widths[1]
            with self.assertRaises(AssertionError):
                window.check_result(rows, widths)

    def test_unsupported_order_refused_before_build(self):
        for widths in ((1, 32), (32, 1), (2, 8), (8, 16), (8, 4), (8, 8), (True, 8), (8, 1.0)):
            with self.assertRaisesRegex(ValueError, "unbound width order"):
                window.adapt_job("", "/example", 5, widths)

    def test_inconclusive(self):
        rows = sample()
        r = rows["probe"]["result"]
        r.update(rc=3, status="inconclusive", raw="", report=None)
        self.assertFalse(window.check_result(rows, (1, 2)))
        for key, value in (("status", "ok"), ("rc", 0), ("raw", "data"),
                           ("report", {}), ("group_empty", False)):
            with patch.dict(r, {key: value}), self.assertRaises(AssertionError):
                window.check_result(rows, (1, 2))

    def test_interruption_plan(self):
        widths = (2, 16)
        for prefix in (1, 15):
            rows = sample(widths)
            probe = rows["probe"]["result"]
            rows["spent"]["prefix"] = probe["prefix"] = prefix
            for name, width, issued in (("first", 2, 1), ("second", 16, prefix)):
                probe["report"][name] = dict(width=width, held={"count": 2}, prefix=issued,
                    cancelled=width-issued, signal_to_drained_ns=5, signal_to_ack_ns=7,
                    first_ready_ns=9, first_accounted_ns=12)
            self.assertTrue(window.check_result(rows, widths, prefix))
            for field, wrong in (("prefix", True), ("cancelled", 0), ("signal_to_ack_ns", 4),
                                 ("first_accounted_ns", 8)):
                with patch.dict(probe["report"]["second"], {field: wrong}), self.assertRaises(AssertionError):
                    window.check_result(rows, widths, prefix)
            probe.update(rc=3, status="inconclusive", raw="", report=None)
            self.assertFalse(window.check_result(rows, widths, prefix))
            with self.assertRaises(AssertionError):
                window.check_result(rows, widths, 16-prefix)
        for prefix in (True, 1.0, 0, 2, 16, None):
            with self.assertRaises(ValueError):
                window.adapt_job("", "/example", 5, widths, prefix=prefix)

    def test_invalid_facts(self):
        for key, value in (("released", False), ("pid", 1), ("observed", 1),
                           ("end_ns", 20 + 7_500_000_000), ("journals", {})):
            rows = sample()
            rows["probe"]["result"][key] = value
            with self.assertRaises(AssertionError):
                window.check_result(rows, (1, 2))
        rows = sample()
        rows["spent"]["clients"].append(1)
        with self.assertRaises(AssertionError):
            window.check_result(rows, (1, 2))

    def test_reopening_requires_known_exit(self):
        monitor = Mock()
        monitor.check.return_value = True
        channel = Mock()
        channel.step.side_effect = lambda phase="idle", *args: phase
        for outcome in ("ok", "exception", "unknown", "running"):
            probe = sample()["probe"]["result"]
            monitor.worker_gone.return_value = outcome != "unknown"
            probe["group_empty"] = outcome != "running"
            runner = Mock(return_value=probe)
            if outcome == "exception":
                runner.side_effect = RuntimeError()
            fake = SimpleNamespace(run=runner, verify_kit=Mock())
            env = dict(os=os, time=time, P=Path, PROBE_ROOT="/example", PROBE_WIDTHS=(1, 2), PROBE_PREFIX=None,
                       PROBE_UID=5, slot="/example/slot", have=lambda k: False, NS=10**9,
                       ac=Mock(), safe_status=Mock(return_value=True), left58=lambda k: 15*10**9,
                       EARLY58={"commit": 1, "spend": 2}, rec=Mock(), ORIGIN_PIN="pin",
                       expected=dict(physical_uuids=["uuid"]), PROBE_UNRESOLVED=False,
                       err=str, metrics26=Mock(), extract26=lambda raw: ({}, engine()))
            with patch.dict(sys.modules, offline_burst=fake), patch.dict(vars(window), env):
                args = (channel, monitor, lambda: True, lambda: True, lambda: True, engine())
                if outcome == "ok":
                    window.offline_probe(*args)
                    self.assertFalse(window.PROBE_UNRESOLVED)
                else:
                    with self.assertRaises((RuntimeError, AssertionError)):
                        window.offline_probe(*args)
                    self.assertTrue(window.PROBE_UNRESOLVED)


if __name__ == "__main__":
    unittest.main()
