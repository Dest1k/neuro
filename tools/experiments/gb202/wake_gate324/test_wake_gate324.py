# SPDX-License-Identifier: MIT
"""Deterministic WAKEGATE324 caller/observer contracts."""
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "wake_bound319"))
from wake_bound319 import WakeWindow as LegacyWindow, run_window as legacy_run_window
from wake_gate324 import (IN_IGNORED, IN_MODIFY, IN_UNMOUNT, GateWindow,
                          gate_wait, run_gate)


def event(mask=IN_MODIFY):
    return struct.pack("=iIII", 11, mask, 0, 0)


def completion(value=True):
    return {str(rank): value for rank in range(4)}


class FakeClock:
    def __init__(self, now=0):
        self.now = now
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += round(seconds * 1e9)


class FakeLease:
    def __init__(self, observer, requested_key):
        self.observer = observer
        self.key = observer.lease_key or requested_key
        self.fd = 11

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.observer.owner = None
        self.observer.releases += 1


class FakeObserver:
    def __init__(self):
        self.pending = False
        self.ready = False
        self.owner = None
        self.deny_claim = False
        self.lease_key = None
        self.claims = []
        self.releases = 0
        self.wait_calls = 0

    def claim(self, key):
        self.claims.append(key)
        if self.deny_claim or self.owner is not None or self.pending or self.ready:
            return None
        self.owner = key
        return FakeLease(self, key)

    def wait(self):
        self.wait_calls += 1
        raise AssertionError("observer.wait must not consume another consumer's event")


class WakeGate324Tests(unittest.TestCase):
    def controls(self):
        return dict(ready=lambda: True, current=lambda: True,
                    stop=lambda: False, revoked=lambda: False)

    def test_legacy_tuple_truthiness_and_strict_unpacking(self):
        complete = completion()
        legacy = legacy_run_window(
            LegacyWindow(5_000_000), None, lambda: "2",
            lambda: (False, "2", complete), **self.controls(), clock=FakeClock(),
            select_fn=lambda *_args: self.fail("legacy ready must not wait"))
        self.assertEqual(legacy["status"], "ready")

        clock = FakeClock()
        observer = FakeObserver()

        def timeout(*_args):
            clock.now = 5_000_000
            return [], [], []

        result = run_gate(
            GateWindow(5_000_000), observer, lambda: (False, "2", complete),
            lambda path: path, **self.controls(), clock=clock, select_fn=timeout,
            sleep_fn=clock.sleep)
        self.assertEqual(result["status"], "stalled")
        self.assertEqual(result["wake"], "timeout")
        self.assertEqual(observer.claims, ["2"])

    def test_malformed_or_incomplete_readiness_is_rejected(self):
        cases = ((TypeError, True),
                 (ValueError, (True, None, completion(False))),
                 (ValueError, (False, None, completion())))
        for error, inspection in cases:
            with self.subTest(inspection=inspection):
                with self.assertRaises(error):
                    run_gate(GateWindow(5_000_000), FakeObserver(),
                             lambda inspection=inspection: inspection, lambda path: path,
                             **self.controls(), clock=FakeClock(),
                             select_fn=lambda *_args: self.fail("invalid readiness waited"))

    def test_modify_batch_has_one_early_exit_and_releases_lease(self):
        clock = FakeClock()
        observer = FakeObserver()
        window = GateWindow(5_000_000)
        calls = []

        def selected(*_args):
            self.assertEqual(observer.owner, "0")
            calls.append("select")
            clock.now += 1_000_000
            return [11], [], []

        def read(_fd, _size):
            self.assertEqual(observer.owner, "0")
            calls.append("read")
            return event() * 3

        first = gate_wait(observer, "0", window, clock=clock,
                          select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        second = gate_wait(observer, "1", window, clock=clock,
                           select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(first, ("notified", None))
        self.assertEqual(second, ("exited", None))
        self.assertEqual(calls, ["select", "read"])
        self.assertEqual(observer.claims, ["0"])
        self.assertEqual(observer.releases, 1)
        self.assertIsNone(observer.owner)
        self.assertEqual(observer.wait_calls, 0)

        reentry = run_gate(window, observer, lambda: (False, "0", completion()),
                           lambda path: path, **self.controls(), clock=clock,
                           select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "stalled")
        self.assertEqual(observer.claims, ["0"])
        self.assertEqual(clock.sleeps, [0.004])
        self.assertEqual(clock.now, 5_000_000)

    def test_foreign_masks_and_mixed_batches_fall_back(self):
        for raw in (event(mask=1), event() + event(mask=1)):
            with self.subTest(raw=raw):
                clock = FakeClock()
                observer = FakeObserver()
                status, error = gate_wait(
                    observer, "0", GateWindow(5_000_000), clock=clock,
                    select_fn=lambda *_args: ([11], [], []),
                    read_fn=lambda *_args: raw, sleep_fn=clock.sleep)
                self.assertEqual((status, error), ("fallback", "unexpected-mask"))
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(observer.releases, 1)
                self.assertIsNone(observer.owner)

    def test_ignored_unmount_and_mixed_source_loss_fail_closed(self):
        for raw in (event(IN_IGNORED), event(IN_UNMOUNT),
                    event() + event(IN_IGNORED), event(IN_UNMOUNT) + event()):
            with self.subTest(raw=raw):
                clock = FakeClock()
                observer = FakeObserver()
                status, error = gate_wait(
                    observer, "0", GateWindow(5_000_000), clock=clock,
                    select_fn=lambda *_args: ([11], [], []),
                    read_fn=lambda *_args: raw, sleep_fn=clock.sleep)
                self.assertEqual((status, error), ("fallback", "source-lost"))
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(observer.releases, 1)

    def test_pending_or_ready_observer_uses_only_remaining_budget(self):
        for flag in ("pending", "ready"):
            with self.subTest(flag=flag):
                clock = FakeClock(4_000_000)
                observer = FakeObserver()
                setattr(observer, flag, True)
                status, error = gate_wait(
                    observer, "0", GateWindow(5_000_000), clock=clock,
                    select_fn=lambda *_args: self.fail("busy observer selected"),
                    sleep_fn=clock.sleep)
                self.assertEqual((status, error), ("fallback", "observer-busy"))
                self.assertEqual(observer.claims, [])
                self.assertEqual(clock.sleeps, [0.001])
                self.assertEqual(clock.now, 5_000_000)

    def test_claim_is_mandatory_even_when_busy_flags_are_clear(self):
        clock = FakeClock()
        observer = FakeObserver()
        observer.deny_claim = True
        status, error = gate_wait(
            observer, "0", GateWindow(5_000_000), clock=clock,
            select_fn=lambda *_args: self.fail("unowned fd selected"), sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "observer-busy"))
        self.assertEqual(observer.claims, ["0"])
        self.assertEqual(clock.sleeps, [0.005])

        clock = FakeClock()
        observer = FakeObserver()
        observer.lease_key = "other"
        status, error = gate_wait(
            observer, "0", GateWindow(5_000_000), clock=clock,
            select_fn=lambda *_args: self.fail("wrong lease selected"), sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "wrong-lease"))
        self.assertEqual(observer.releases, 1)

    def test_stop_and_revoke_between_passes_override_ready_result(self):
        for terminal in ("stop", "revoked"):
            with self.subTest(terminal=terminal):
                clock = FakeClock()
                observer = FakeObserver()
                calls = []
                inspections = []

                def flag(name):
                    calls.append(name)
                    return name == terminal and calls.count(name) == 2

                def inspect():
                    inspections.append("inspect")
                    if len(inspections) > 1:
                        raise AssertionError("terminal pass must not inspect readiness")
                    return False, "0", completion()

                result = run_gate(
                    GateWindow(5_000_000), observer, inspect, lambda path: path,
                    ready=lambda: flag("ready") or True,
                    current=lambda: flag("current") or True,
                    stop=lambda: flag("stop"), revoked=lambda: flag("revoked"),
                    clock=clock, select_fn=lambda *_args: ([11], [], []),
                    read_fn=lambda *_args: event(), sleep_fn=clock.sleep)
                self.assertEqual(result["status"], terminal)
                self.assertEqual(result["passes"], ["stalled", terminal])
                self.assertEqual(len(inspections), 1)
                self.assertEqual(clock.sleeps, [])

    def test_readiness_alone_does_not_override_revocation(self):
        observer = FakeObserver()
        inspections = []
        result = run_gate(
            GateWindow(5_000_000), observer,
            lambda: inspections.append("inspect") or (True, None, completion()),
            lambda path: path, ready=lambda: True, current=lambda: True,
            stop=lambda: False, revoked=lambda: True, clock=FakeClock(),
            select_fn=lambda *_args: self.fail("revoked readiness waited"))
        self.assertEqual(result["status"], "revoked")
        self.assertEqual(inspections, [])
        self.assertEqual(observer.claims, [])

    def test_report_declares_scope_and_ownership_requirement(self):
        report = json.loads((HERE.parents[3] / "reports" / "wake-gate324-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "wake_gate324.v1")
        self.assertEqual(report["task_id"], "NEURO-WAKEGATE324-20261224")
        self.assertEqual(report["base_commit"],
                         "a7fdffbcce01ccd9d8cae5ac04f7125589b9edcb")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertTrue(report["contracts"]["strict_readiness"]["passed"])
        self.assertTrue(report["contracts"]["exclusive_fd_lease"]["required"])
        self.assertEqual(report["contracts"]["accepted_event_mask"], "IN_MODIFY only")


if __name__ == "__main__":
    unittest.main()
