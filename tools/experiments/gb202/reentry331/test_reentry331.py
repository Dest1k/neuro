# SPDX-License-Identifier: MIT
"""Deterministic REENTRY331 contracts against the real observer interface."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "wake_gate324"))
from wake_gate324 import (IN_MODIFY, GateWindow, SoleConsumerAdapter,
                          gate_wait, run_gate)

DRAIN_SHA256 = "b4b47c3a2f13e5c1c0cb1db17a3972a15dc09d8ac23d18e52ff714933f9c6fc5"
DRAIN_PATH = REPO / "tools" / "drain_observation.py"
if hashlib.sha256(DRAIN_PATH.read_bytes()).hexdigest() != DRAIN_SHA256:
    raise RuntimeError("unexpected drain_observation source")
sys.path.insert(0, str(DRAIN_PATH.parent))
from drain_observation import _Observer as RealObserver


def event():
    return struct.pack("=iIII", 11, IN_MODIFY, 0, 0)


def completion():
    return {str(rank): True for rank in range(4)}


class FakeClock:
    def __init__(self, now=0):
        self.now = now
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += round(seconds * 1e9)


class Lease:
    def __init__(self, observer, key):
        self.observer = observer
        self.key = key
        self.fd = 11

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.observer.owner = None


class ClaimObserver:
    def __init__(self):
        self.pending = False
        self.ready = False
        self.owner = None
        self.claims = []

    def claim(self, key):
        self.claims.append(key)
        if self.owner is not None:
            return None
        self.owner = key
        return Lease(self, key)


class Reentry331Tests(unittest.TestCase):
    def controls(self):
        return dict(ready=lambda: True, current=lambda: True,
                    stop=lambda: False, revoked=lambda: False)

    def test_used_window_skips_inspect_and_honors_fresh_controls(self):
        clock = FakeClock()
        observer = ClaimObserver()
        window = GateWindow(5_000_000)
        inspections = []
        outcomes = iter(((False, "0", completion()), (True, None, completion())))
        calls = []

        def inspect():
            inspections.append(clock.now)
            return next(outcomes)

        def selected(*_args):
            calls.append("select")
            clock.now = 1_000_000
            return [11], [], []

        def read(*_args):
            calls.append("read")
            return event()

        first = run_gate(window, observer, inspect, lambda path: path,
                         **self.controls(), clock=clock, select_fn=selected,
                         read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(first["status"], "ready")
        self.assertEqual(inspections, [0, 1_000_000])
        self.assertEqual(calls, ["select", "read"])

        def unexpected_inspect():
            self.fail("used window performed another inspect")

        def unexpected_ready_current():
            self.fail("used window rechecked ready/current")

        stopped = run_gate(window, observer, unexpected_inspect, lambda path: path,
                           ready=unexpected_ready_current, current=unexpected_ready_current,
                           stop=lambda: True, revoked=lambda: False, clock=clock,
                           select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        revoked = run_gate(window, observer, unexpected_inspect, lambda path: path,
                           ready=unexpected_ready_current, current=unexpected_ready_current,
                           stop=lambda: False, revoked=lambda: True, clock=clock,
                           select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(stopped["status"], "stop")
        self.assertEqual(revoked["status"], "revoked")
        self.assertEqual(clock.now, 1_000_000)

        spent = run_gate(window, observer, unexpected_inspect, lambda path: path,
                         ready=unexpected_ready_current, current=unexpected_ready_current,
                         stop=lambda: False, revoked=lambda: False, clock=clock,
                         select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(spent["status"], "spent")
        self.assertNotEqual(spent["status"], "ready")
        self.assertEqual(spent["wake"], "unused")
        self.assertEqual(inspections, [0, 1_000_000])
        self.assertEqual(calls, ["select", "read"])
        self.assertEqual(observer.claims, ["0"])
        self.assertEqual(clock.sleeps, [0.004])
        self.assertEqual(clock.now, 5_000_000)

    def test_stalled_remainder_and_fresh_next_window(self):
        clock = FakeClock()
        observer = ClaimObserver()
        inspections = iter(((False, "0", completion()), (False, "0", completion())))

        def selected(*_args):
            clock.now = 1_000_000
            return [11], [], []

        stalled = run_gate(
            GateWindow(5_000_000), observer, lambda: next(inspections),
            lambda path: path, **self.controls(), clock=clock, select_fn=selected,
            read_fn=lambda *_args: event(), sleep_fn=clock.sleep)
        self.assertEqual(stalled["status"], "stalled")
        self.assertEqual(clock.sleeps, [0.004])
        self.assertEqual(clock.now, 5_000_000)

        fresh_inspections = []
        fresh = run_gate(
            GateWindow(10_000_000), observer,
            lambda: fresh_inspections.append(clock.now) or (True, None, completion()),
            lambda path: path, **self.controls(), clock=clock,
            select_fn=lambda *_args: self.fail("fresh readiness must not wait"),
            sleep_fn=clock.sleep)
        self.assertEqual(fresh["status"], "ready")
        self.assertEqual(fresh_inspections, [5_000_000])
        self.assertEqual(observer.claims, ["0"])

    def test_real_observer_without_claim_fails_closed(self):
        for state in ("empty", "pending", "ready"):
            with self.subTest(state=state):
                clock = FakeClock()
                observer = RealObserver({11: ("0", None)})
                if state == "pending":
                    observer.pending[11] = bytearray()
                elif state == "ready":
                    observer.ready.add(11)
                status, error = gate_wait(
                    observer, "0", GateWindow(5_000_000), clock=clock,
                    select_fn=lambda *_args: self.fail("unadapted observer selected"),
                    sleep_fn=clock.sleep)
                self.assertEqual((status, error), ("fallback", "claim-unavailable"))
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(clock.now, 5_000_000)

    def test_single_consumer_adapter_matches_real_observer(self):
        clock = FakeClock()
        observer = RealObserver({11: ("0", None)})
        observer.wait = lambda *_args: self.fail("observer.wait must not be called")
        adapted = SoleConsumerAdapter(observer)
        status, error = gate_wait(
            adapted, "0", GateWindow(5_000_000), clock=clock,
            select_fn=lambda *_args: ([11], [], []),
            read_fn=lambda *_args: event(), sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("notified", None))
        self.assertEqual(observer.pending, {})
        self.assertEqual(observer.ready, set())
        self.assertEqual(clock.sleeps, [])

        clock = FakeClock(4_000_000)
        observer = RealObserver({11: ("0", None)})
        observer.ready.add(11)
        status, error = gate_wait(
            SoleConsumerAdapter(observer), "0", GateWindow(5_000_000), clock=clock,
            select_fn=lambda *_args: self.fail("busy real observer selected"),
            sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "observer-busy"))
        self.assertEqual(clock.sleeps, [0.001])

    def test_report_binds_real_source_and_reentry_contract(self):
        report = json.loads((REPO / "reports" / "reentry331-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "reentry331.v1")
        self.assertEqual(report["task_id"], "NEURO-REENTRY331-20261224")
        self.assertEqual(report["base_commit"],
                         "d81089780981524faa0043acc0e51f55f24273fa")
        self.assertEqual(report["real_observer_source"]["sha256"], DRAIN_SHA256)
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["previous_reports_changed"])
        self.assertTrue(report["contracts"]["used_window_skips_inspect"])
        self.assertTrue(report["contracts"]["single_consumer_required"])


if __name__ == "__main__":
    unittest.main()
