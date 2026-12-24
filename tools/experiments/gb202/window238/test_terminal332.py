# SPDX-License-Identifier: MIT
"""Boundary observations for one historical prototype. Never authorize work."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import test_queue333 as queue

REPO = os.environ.get("WINDOW238_TERMINAL332")
COMMIT = "12cfd769346e1de3caf71e39156225e611ea6154"
PIN = "8028addb31a240d5600cac643a8b78450d7b95039bde5ee987bdfe75369c8ef3"


@unittest.skipUnless(REPO, "provide local TERMINAL332 Git tree")
class Terminal332(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        blob = subprocess.check_output(["git", "-C", REPO, "show", f"{COMMIT}:{queue.GATE}"])
        cls.gate = queue.checked_module(blob, PIN, "terminal332")

    def setUp(self):
        self.w = self.gate.GateWindow(5_000_000)
        self.stopped = self.revoked = False
        self.sleeps = []
        self.calls = 0

    def inspect(self):
        self.calls += 1
        return True, None, dict.fromkeys("0123", True)

    def invoke(self, inspect=None):
        return self.gate.run_gate(
            self.w, None, inspect or self.inspect, str, ready=lambda: True, current=lambda: True,
            stop=lambda: self.stopped, revoked=lambda: self.revoked, clock=lambda: 0,
            select_fn=self.fail, read_fn=self.fail, sleep_fn=self.sleeps.append)["status"]

    def test_sequential(self):
        self.assertEqual(self.invoke(), "ready")
        self.assertEqual(self.invoke(), "spent")
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.sleeps, [0.005])

    def test_terminal(self):
        for flag, result in (("stopped", "stop"), ("revoked", "revoked")):
            for during in (True, False):
                self.w = self.gate.GateWindow(5_000_000)
                setattr(self, flag, not during)

                def changed():
                    self.assertTrue(during)
                    setattr(self, flag, True)
                    return self.inspect()

                self.assertEqual(self.invoke(changed), result)
                setattr(self, flag, False)
                self.assertEqual(self.invoke(self.fail), "spent")
        self.assertEqual(self.sleeps, [])

    def test_ordinary_failure(self):
        def error():
            raise RuntimeError("inspect")
        with self.assertRaisesRegex(RuntimeError, "inspect"):
            self.invoke(error)
        self.assertEqual(self.invoke(self.fail), "spent")
        self.assertEqual(self.sleeps, [])

    # Counterexamples below record the old behavior for this commit only.
    # A successor must block reuse, not preserve these outcomes.
    def test_nested_counterexample(self):
        inner = []

        def nested():
            inner.append(self.invoke())
            return self.inspect()

        outer = self.invoke(nested)
        self.assertEqual(inner + [outer], ["ready", "ready"])
        self.assertEqual(self.calls, 2)

    def test_cancellation_counterexample(self):
        def cancel():
            raise asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            self.invoke(cancel)
        self.assertEqual(self.invoke(), "ready")

    def test_direct_wait_counterexample(self):
        def broken(key):
            raise RuntimeError("claim")
        with self.assertRaisesRegex(RuntimeError, "claim"):
            self.gate.gate_wait(SimpleNamespace(claim=broken), "0", self.w, clock=lambda: 0,
                                select_fn=self.fail, read_fn=self.fail, sleep_fn=self.fail)
        self.assertEqual(self.invoke(), "ready")


@unittest.skipUnless(REPO and sys.platform == "linux", "provide local TERMINAL332 Git tree on Linux")
class TerminalQueue332(queue.Queue333):
    # The base fixture tests historical REENTRY331, here we select TERMINAL332
    # without changing its pins for other tests in this process.
    __unittest_skip__ = not (REPO and sys.platform == "linux")

    @classmethod
    def setUpClass(cls):
        with patch.multiple(queue, GATE_REPO=REPO, COMMIT=COMMIT, GATE_PIN=PIN):
            super().setUpClass()


if __name__ == "__main__":
    unittest.main()
