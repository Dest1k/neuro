# SPDX-License-Identifier: MIT
"""Replay ONESHOT349 against append-only streams with explicit read sizes."""
from hashlib import sha256
import os
import subprocess
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

REPO = os.environ.get("WINDOW238_ONESHOT349")
COMMIT = "648701212150f8237a4baaa389568514e5b54c02"
MS = 1_000_000
D = 5 * MS
EARLY = ((MS, 0, b"11\n"),)
MID = ((MS, 0, b"11"), (2_500_000, 0, b"\n"))


def load(name, pin):
    path = f"tools/experiments/gb202/{name}/{name}.py"
    raw = subprocess.check_output(["git", "-C", REPO, "show", f"{COMMIT}:{path}"])
    if sha256(raw).hexdigest() != pin:
        raise ValueError("unexpected prototype")
    module = ModuleType(name)
    exec(compile(raw, path, "exec", dont_inherit=True), vars(module))
    return module


class Trace:
    def __init__(self, events, full=0, probe=0, late=0, lag=(0,)):
        self.events = events
        self.full, self.probe, self.late = full, probe, late
        self.now = 0
        self.initial = {k: b"10\n" if k in lag else b"10\n11\n" for k in range(4)}
        self.sizes = []
        self.starts = []

    def read(self, k):
        raw = self.initial[k] + b"".join(
            value for at, rank, value in self.events if rank == k and at <= self.now)
        self.sizes.append(len(raw))
        return raw

    def inspect(self):
        self.starts.append(self.now)
        data = {k: self.read(k) for k in self.initial}
        self.snapshot = {k: len(v) for k, v in data.items()}
        missing = next((k for k, v in data.items() if not v.endswith(b"11\n")), None)
        self.now += self.full
        return missing is None, missing, {k: v.endswith(b"\n") for k, v in data.items()}

    def version(self, key):
        size = len(self.read(key))
        self.now += self.probe
        return size

    def sleep(self, seconds):
        self.now += round(seconds * 1e9) + self.late
        self.late = 0


@unittest.skipUnless(REPO, "set WINDOW238_ONESHOT349 to a NEURO checkout with the research commit")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate = load("wake_gate324", "01e8557fa4cada4aba694ec516357734ea0f60bf644b29455dc07580f1e2ed80")
        with patch.dict(sys.modules, wake_gate324=cls.gate):
            cls.api = load("oneshot349", "ea4148e8856dce1fadb60e27a13b04a1493ffbb66d2f78e00b8f7b0ac9b9f735")

    def run_trace(self, t, mode, check=2*MS, window=None, **controls):
        w = window if window is not None else self.gate.GateWindow(D)
        before = len(t.sizes)
        callbacks = dict(ready=lambda: True, current=lambda: True,
                         stop=lambda: False, revoked=lambda: False)
        callbacks.update(controls)
        out = self.api.run_one(w, t.inspect, lambda: t.snapshot, t.version, int,
                               mode=mode, checkpoint_ns=check, clock=lambda: t.now,
                               sleep_fn=t.sleep, **callbacks)
        self.assertEqual(len(t.sizes)-before, out["rank_reads"])
        return out["status"], t.now, out["rank_reads"], sum(t.sizes[before:])

    def test_bytes(self):
        for events, lag, expected in (
            (EARLY, (0,), [(2, 8, 45), (2, 9, 51), (5, 8, 45)]),
            (((3*MS, 0, b"11\n"),), (0,), [(5, 12, 66), (5, 9, 48), (5, 8, 45)]),
            (MID, (0,), [(5, 12, 68), (5, 13, 73), (5, 8, 45)]),
            (EARLY + ((4*MS, 1, b"11\n"),), (0, 1),
             [(5, 12, 63), (5, 13, 69), (5, 8, 42)]),
        ):
            for mode, (end, calls, size) in zip(("full", "probe", "wait"), expected):
                with self.subTest(mode=mode, events=events):
                    self.assertEqual(self.run_trace(Trace(events, lag=lag), mode),
                                     ("ready", end*MS, calls, size))

    def test_lf_arrives_during_probe(self):
        self.assertEqual(self.run_trace(Trace(MID, probe=MS), "full"), ("ready", D, 12, 68))
        self.assertEqual(self.run_trace(Trace(MID, probe=MS), "probe"), ("ready", 3*MS, 9, 50))
        self.assertEqual(self.run_trace(Trace(MID, probe=MS), "full", 3*MS), ("ready", 3*MS, 8, 45))

    def test_late_first_wake(self):
        for mode in ("full", "probe"):
            t = Trace(EARLY, late=1)
            self.assertEqual(self.run_trace(t, mode), ("ready", D, 8, 45))
            self.assertEqual(t.starts, [0, D])

    def test_positive_cost_at_deadline(self):
        for mode in ("full", "probe", "wait"):
            t = Trace(((3*MS, 0, b"11\n"),), full=1)
            self.assertEqual(self.run_trace(t, mode)[:2], ("timeout", D+1))
            self.assertEqual(t.starts[-1], D)

    def test_fresh_controls_and_current(self):
        for key in ("stop", "revoked"):
            for mode in ("full", "probe", "wait"):
                t = Trace(EARLY)
                self.assertEqual(self.run_trace(t, mode, **{key: lambda: t.now >= MS})[0], key)
                self.assertEqual(t.starts, [0])
        t = Trace(EARLY, full=10)
        w = self.gate.GateWindow(D)
        with self.assertRaisesRegex(RuntimeError, "current check failed after inspect"):
            self.run_trace(t, "full", window=w, current=lambda: t.now <= 2*MS)
        self.assertEqual(w._result, ("callback-error", "RuntimeError"))
        self.assertEqual(self.run_trace(t, "full", window=w), ("spent", 2*MS+10, 0, 0))

    def test_reentry_during_revocation(self):
        w = self.gate.GateWindow(D)
        t = Trace(EARLY)
        self.assertEqual(self.run_trace(t, "full", window=w)[0], "ready")
        self.assertEqual(self.run_trace(t, "full", window=w, revoked=lambda: t.now >= 3*MS),
                         ("spent", D, 0, 0))
        self.assertEqual(w._result, ("ready", None))
        with self.assertRaises(ZeroDivisionError):
            self.run_trace(t, "full", window=w, stop=lambda: 1/0)
        self.assertEqual(w._result, ("ready", None))
        self.assertIsNone(w._owner)
