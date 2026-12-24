# SPDX-License-Identifier: MIT
"""Deterministic TERMINAL332 transition contracts for one GateWindow."""
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "wake_gate324"))
from wake_gate324 import IN_MODIFY, GateWindow, run_gate


def completion():
    return {str(rank): True for rank in range(4)}


def event():
    return struct.pack("=iIII", 11, IN_MODIFY, 0, 0)


class CallbackFailure(RuntimeError):
    pass


class FakeClock:
    def __init__(self):
        self.now = 0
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


class Terminal332Tests(unittest.TestCase):
    def controls(self):
        return dict(ready=lambda: True, current=lambda: True,
                    stop=lambda: False, revoked=lambda: False)

    def test_immediate_ready_consumes_window_before_reentry(self):
        clock = FakeClock()
        window = GateWindow(5_000_000)
        inspections = []

        def inspect():
            inspections.append(clock.now)
            return True, None, completion()

        first = run_gate(window, None, inspect, lambda path: path,
                         **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(first["status"], "ready")
        self.assertEqual(inspections, [0])

        def unexpected_inspect():
            self.fail("used window repeated inspect")

        stopped = run_gate(window, None, unexpected_inspect, lambda path: path,
                           ready=lambda: True, current=lambda: True,
                           stop=lambda: True, revoked=lambda: False,
                           clock=clock, sleep_fn=clock.sleep)
        revoked = run_gate(window, None, unexpected_inspect, lambda path: path,
                           ready=lambda: True, current=lambda: True,
                           stop=lambda: False, revoked=lambda: True,
                           clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(stopped["status"], "stop")
        self.assertEqual(revoked["status"], "revoked")
        self.assertEqual(clock.sleeps, [])

        spent = run_gate(window, None, unexpected_inspect, lambda path: path,
                         **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(spent["status"], "spent")
        self.assertEqual(inspections, [0])
        self.assertEqual(clock.sleeps, [0.005])

        fresh = run_gate(GateWindow(10_000_000), None, inspect, lambda path: path,
                         **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(fresh["status"], "ready")
        self.assertEqual(inspections, [0, 5_000_000])

    def test_first_stop_or_revoke_is_sticky_and_never_sleeps(self):
        for terminal in ("stop", "revoked"):
            with self.subTest(terminal=terminal):
                clock = FakeClock()
                window = GateWindow(5_000_000)
                flags = {"stop": False, "revoked": False}
                flags[terminal] = True
                first = run_gate(
                    window, None, lambda: self.fail("terminal inspected"), lambda path: path,
                    ready=lambda: self.fail("terminal called ready"),
                    current=lambda: self.fail("terminal called current"),
                    stop=lambda: flags["stop"], revoked=lambda: flags["revoked"],
                    clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(first["status"], terminal)
                flags[terminal] = False
                second = run_gate(
                    window, None, lambda: self.fail("terminal window reinspected"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(second["status"], "spent")
                self.assertNotEqual(second["status"], "ready")
                self.assertEqual(clock.now, 0)
                self.assertEqual(clock.sleeps, [])

    def test_stop_or_revoke_inside_inspect_is_caught_before_ready(self):
        for terminal in ("stop", "revoked"):
            with self.subTest(terminal=terminal):
                clock = FakeClock()
                flags = {"stop": False, "revoked": False}

                def inspect():
                    flags[terminal] = True
                    return True, None, completion()

                window = GateWindow(5_000_000)
                result = run_gate(
                    window, None, inspect, lambda path: path,
                    ready=lambda: True, current=lambda: True,
                    stop=lambda: flags["stop"], revoked=lambda: flags["revoked"],
                    clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(result["status"], terminal)
                self.assertNotEqual(result["status"], "ready")
                flags[terminal] = False
                reentry = run_gate(
                    window, None, lambda: self.fail("terminal window reinspected"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(reentry["status"], "spent")
                self.assertEqual(clock.sleeps, [])

    def test_callback_exceptions_consume_window_and_reraise(self):
        cases = ("ready", "current", "stop", "revoked", "inspect", "key_of", "select")
        for case in cases:
            with self.subTest(case=case):
                clock = FakeClock()
                observer = ClaimObserver()
                window = GateWindow(5_000_000)
                controls = self.controls()
                inspection = lambda: (True, None, completion())
                key_of = lambda path: path
                select_fn = lambda *_args: ([], [], [])

                def fail(*_args):
                    raise CallbackFailure(case)

                if case in controls:
                    controls[case] = fail
                elif case == "inspect":
                    inspection = fail
                elif case == "key_of":
                    inspection = lambda: (False, "0", completion())
                    key_of = fail
                elif case == "select":
                    inspection = lambda: (False, "0", completion())
                    select_fn = fail
                with self.assertRaises(CallbackFailure):
                    run_gate(window, observer, inspection, key_of, **controls,
                             clock=clock, select_fn=select_fn,
                             read_fn=lambda *_args: event(), sleep_fn=clock.sleep)
                reentry = run_gate(
                    window, observer, lambda: self.fail("failed window reinspected"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(reentry["status"], "spent")
                self.assertNotEqual(reentry["status"], "ready")
                self.assertEqual(clock.sleeps, [])
                self.assertEqual(clock.now, 0)

    def test_callback_failure_after_notification_is_terminal(self):
        clock = FakeClock()
        observer = ClaimObserver()
        window = GateWindow(5_000_000)
        inspections = []

        def inspect():
            inspections.append(clock.now)
            if len(inspections) == 2:
                raise CallbackFailure("second inspect")
            return False, "0", completion()

        def selected(*_args):
            clock.now = 1_000_000
            return [11], [], []

        with self.assertRaises(CallbackFailure):
            run_gate(window, observer, inspect, lambda path: path,
                     **self.controls(), clock=clock, select_fn=selected,
                     read_fn=lambda *_args: event(), sleep_fn=clock.sleep)
        reentry = run_gate(
            window, observer, lambda: self.fail("failed window reinspected"),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(inspections, [0, 1_000_000])
        self.assertEqual(observer.claims, ["0"])
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(clock.now, 1_000_000)

    def test_operational_callback_failures_consume_fallback_window(self):
        for case in ("select", "read"):
            with self.subTest(case=case):
                clock = FakeClock()
                observer = ClaimObserver()
                window = GateWindow(5_000_000)

                def failed(*_args):
                    raise OSError(case)

                first = run_gate(
                    window, observer, lambda: (False, "0", completion()),
                    lambda path: path, **self.controls(), clock=clock,
                    select_fn=failed if case == "select" else lambda *_args: ([11], [], []),
                    read_fn=failed if case == "read" else lambda *_args: event(),
                    sleep_fn=clock.sleep)
                self.assertEqual(first["status"], "stalled")
                self.assertEqual(first["wake"], "fallback")
                self.assertEqual(first["error"], "OSError")
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(clock.now, 5_000_000)

                reentry = run_gate(
                    window, observer, lambda: self.fail("fallback window reinspected"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(reentry["status"], "spent")
                self.assertNotEqual(reentry["status"], "ready")
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(observer.claims, ["0"])

    def test_stalled_notified_terminal_transitions_and_new_window(self):
        for second_ready in (False, True):
            with self.subTest(second_ready=second_ready):
                clock = FakeClock()
                observer = ClaimObserver()
                window = GateWindow(5_000_000)
                outcomes = iter(((False, "0", completion()),
                                 (second_ready, None if second_ready else "0", completion())))

                def selected(*_args):
                    clock.now = 1_000_000
                    return [11], [], []

                first = run_gate(window, observer, lambda: next(outcomes),
                                 lambda path: path, **self.controls(), clock=clock,
                                 select_fn=selected, read_fn=lambda *_args: event(),
                                 sleep_fn=clock.sleep)
                self.assertEqual(first["status"], "ready" if second_ready else "stalled")
                expected_sleeps = [] if second_ready else [0.004]
                self.assertEqual(clock.sleeps, expected_sleeps)

                reentry = run_gate(
                    window, observer, lambda: self.fail("used window reinspected"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(reentry["status"], "spent")
                self.assertEqual(clock.sleeps, [0.004])
                self.assertEqual(clock.now, 5_000_000)

                fresh = run_gate(
                    GateWindow(10_000_000), observer,
                    lambda: (True, None, completion()), lambda path: path,
                    **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(fresh["status"], "ready")
                self.assertEqual(observer.claims, ["0"])

    def test_report_contains_final_transition_table_and_guarantee_boundary(self):
        report = json.loads((REPO / "reports" / "terminal332-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "terminal332.v1")
        self.assertEqual(report["task_id"], "NEURO-TERMINAL332-20261224")
        self.assertEqual(report["base_commit"],
                         "50b2ce34dc315be55660ebed3306d874e5ebb929")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["previous_reports_changed"])
        self.assertFalse(report["real_observers_used"])
        self.assertFalse(report["stale_inotify_or_arm_wait_checked"])
        self.assertTrue(report["post_inspect_stop_revoke_check"])
        self.assertTrue(report["external_recheck_before_action_required"])
        self.assertTrue(report["callback_exception_consumes_window"])
        self.assertGreaterEqual(len(report["transitions"]), 6)


if __name__ == "__main__":
    unittest.main()
