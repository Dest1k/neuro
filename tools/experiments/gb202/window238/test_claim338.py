# SPDX-License-Identifier: MIT
"""Fixed revision, synthetic event source, no live observer or real deadlines."""
import asyncio
import os
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import test_queue333 as queue

REPO = os.environ.get("WINDOW238_CLAIM338")
BASE = "12cfd769346e1de3caf71e39156225e611ea6154"
HEAD = "1189bc158bc1d901d4833526e4cf60bfe52d0227"


def module(commit, pin):
    raw = subprocess.check_output(["git", "-C", REPO, "show", f"{commit}:{queue.GATE}"])
    return queue.checked_module(raw, pin, "gate" + commit[:7])


def throw(error):
    raise error


def snapshot(ready=True):
    return ready, None if ready else "3", dict.fromkeys("0123", ready)


@unittest.skipUnless(REPO, "provide local Git directory containing CLAIM338")
class Claim338(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = module(BASE, "8028addb31a240d5600cac643a8b78450d7b95039bde5ee987bdfe75369c8ef3")
        cls.gate = module(HEAD, "01e8557fa4cada4aba694ec516357734ea0f60bf644b29455dc07580f1e2ed80")

    def setUp(self):
        self.reset_window()

    def reset_window(self):
        self.window = self.gate.GateWindow(5_000_000)
        self.sleeps = []
        self.io = dict(clock=lambda: 0, select_fn=self.fail, read_fn=self.fail,
                       sleep_fn=self.sleeps.append)
        self.callbacks = dict(ready=lambda: True, current=lambda: True,
                              stop=lambda: False, revoked=lambda: False)
        self.observer = self.gate.SoleConsumerAdapter(SimpleNamespace(tails={81: ("3", None)}))

    def invoke(self, inspect=snapshot, **overrides):
        return self.gate.run_gate(self.window, self.observer, inspect, str,
                                  **(self.io | self.callbacks | overrides))["status"]

    def nested(self):
        owner, result = self.window._owner, self.window._result
        self.assertIsNotNone(owner)
        self.assertEqual(self.invoke(self.fail, stop=self.fail), "busy")
        self.assertEqual(self.gate.gate_wait(self.observer, "3", self.window, **self.io),
                         ("busy", "window-busy"))
        self.assertIs(self.window._owner, owner)
        self.assertIs(self.window._result, result)

    def test_owner_from_first_stop_through_second_inspection(self):
        owners, reads, inspections = [], [], []

        def observe():
            self.nested()
            owners.append(self.window._owner)
            return False

        def inspect():
            observe()
            inspections.append(1)
            return snapshot(len(inspections) == 2)

        def read(fd, _limit):
            observe()
            reads.append(fd)
            return struct.pack("=iIII", 1, self.gate.IN_MODIFY, 0, 0)

        self.assertEqual(self.invoke(inspect, stop=observe, read_fn=read,
                                     select_fn=lambda *_: ([81], [], [])), "ready")
        self.assertTrue(all(o is owners[0] for o in owners))
        self.assertEqual((len(inspections), reads), (2, [81]))
        self.assertIsNone(self.window._owner)
        self.assertEqual(self.invoke(self.fail), "spent")

    def test_direct_and_outer_cancellation_identity(self):
        for direct in (True, False):
            for source in ("inspect", "claim", "read"):
                if direct and source == "inspect":
                    continue
                with self.subTest(direct=direct, source=source):
                    self.reset_window()
                    error = asyncio.CancelledError("same instance")
                    if source == "claim":
                        self.observer = SimpleNamespace(claim=lambda *_: throw(error))
                    self.io.update(select_fn=lambda *_: ([81], [], []),
                                   read_fn=lambda *_: throw(error))
                    with self.assertRaises(asyncio.CancelledError) as raised:
                        if direct:
                            self.gate.gate_wait(self.observer, "3", self.window, **self.io)
                        else:
                            self.invoke(lambda: throw(error) if source == "inspect" else snapshot(False))
                    self.assertIs(raised.exception, error)
                    self.assertIsNone(self.window._owner)
                    self.assertEqual(self.invoke(self.fail), "spent")
                    self.assertEqual(self.sleeps, [])

    def test_direct_claim_runtime_error(self):
        error = RuntimeError("claim")
        observer = SimpleNamespace(claim=lambda *_: throw(error))
        with self.assertRaises(RuntimeError) as raised:
            self.gate.gate_wait(observer, "3", self.window, **self.io)
        self.assertIs(raised.exception, error)
        self.assertIsNone(self.window._owner)
        self.assertEqual(self.invoke(self.fail), "spent")

    def test_stop_and_revoke_at_second_pass(self):
        for expected in ("stop", "revoked"):
            self.reset_window()
            flags = dict(stop=False, revoked=False)

            def read(*_):
                flags["revoked"] = True
                flags["stop"] = expected == "stop"
                return struct.pack("=iIII", 1, self.gate.IN_MODIFY, 0, 0)

            self.assertEqual(self.invoke(lambda: snapshot(False), stop=lambda: flags["stop"],
                                         revoked=lambda: flags["revoked"], read_fn=read,
                                         select_fn=lambda *_: ([81], [], [])), expected)
            self.assertEqual(self.invoke(self.fail), "spent")
            self.assertEqual(self.sleeps, [])

    def test_operational_fallback(self):
        self.observer = SimpleNamespace(claim=lambda *_: throw(OSError()))
        self.assertEqual(self.gate.gate_wait(self.observer, "3", self.window, **self.io),
                         ("fallback", "OSError"))
        self.assertEqual(self.sleeps, [0.005])
        self.assertIsNone(self.window._owner)
        self.assertEqual(self.invoke(self.fail, clock=lambda: 5_000_000), "spent")
        self.assertEqual(self.sleeps, [0.005])

    # The next checks document boundaries, not desired behaviour for a successor.
    def test_revocation_after_final_check_requires_external_validation(self):
        # A caller regains control after the last callback. A result cannot
        # describe later changes. A new revocation must still block action.
        flag = [False]
        self.assertEqual(self.invoke(revoked=lambda: flag[0]), "ready")
        flag[0] = True
        self.assertEqual(self.invoke(self.fail, revoked=lambda: flag[0]), "revoked")
        self.assertEqual(self.sleeps, [])

    def test_clock_crossing_during_second_inspect(self):
        now, visits = [0], []

        def inspect():
            visits.append(now[0])
            if len(visits) == 1:
                return snapshot(False)
            now[0] = self.window.deadline_ns + 1
            return snapshot()

        result = self.invoke(inspect, clock=lambda: now[0], select_fn=lambda *_: ([81], [], []),
                             read_fn=lambda *_: struct.pack("=iIII", 1, self.gate.IN_MODIFY, 0, 0))
        self.assertEqual(result, "ready")
        self.assertGreater(now[0], self.window.deadline_ns)
        self.assertEqual(len(visits), 2)
        self.assertIsNone(self.window._owner)
        self.assertEqual(self.invoke(self.fail, clock=lambda: now[0]), "spent")

    def test_exit_can_replace_cancellation(self):
        for choice in ("raise", "suppress"):
            self.reset_window()

            class Lease:
                def __enter__(self):
                    return SimpleNamespace(key="3", fd=81)

                def __exit__(self, *_):
                    if choice == "raise":
                        raise OSError("release")
                    return True

            self.observer = SimpleNamespace(claim=lambda *_: Lease())
            self.io.update(select_fn=lambda *_: ([81], [], []),
                           read_fn=lambda *_: throw(asyncio.CancelledError()))
            if choice == "raise":
                self.assertEqual(self.gate.gate_wait(self.observer, "3", self.window, **self.io),
                                 ("fallback", "OSError"))
                self.assertEqual(self.sleeps, [0.005])
            else:
                with self.assertRaises(UnboundLocalError):
                    self.gate.gate_wait(self.observer, "3", self.window, **self.io)
            self.assertIsNone(self.window._owner)
            self.assertEqual(self.invoke(self.fail, clock=lambda: 5_000_000), "spent")

    def test_used_window_exception_changes_remaining_sleep(self):
        for gate, expected, delays in ((self.before, "ready", [0.005]),
                                       (self.gate, "callback-error", [])):
            window, waits = gate.GateWindow(5_000_000), []

            def run(**changes):
                return gate.run_gate(window, None, snapshot, str, **(
                    self.io | self.callbacks | dict(sleep_fn=waits.append) | changes))["status"]

            self.assertEqual(run(), "ready")
            with self.assertRaises(RuntimeError):
                run(stop=lambda: throw(RuntimeError("stop")))
            self.assertEqual(window._result[0], expected)
            self.assertEqual(run(), "spent")
            self.assertEqual(waits, delays)


if __name__ == "__main__":
    unittest.main()
