# SPDX-License-Identifier: MIT
"""Single-thread ownership and cancellation contracts for CLAIM338."""
import asyncio
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "wake_gate324"))
from wake_gate324 import IN_MODIFY, GateWindow, gate_wait, run_gate


def completion():
    return {str(rank): True for rank in range(4)}


def event():
    return struct.pack("=iIII", 11, IN_MODIFY, 0, 0)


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
    def __init__(self, claim_error=None):
        self.pending = False
        self.ready = False
        self.owner = None
        self.claims = []
        self.claim_error = claim_error

    def claim(self, key):
        self.claims.append(key)
        if self.claim_error is not None:
            raise self.claim_error
        if self.owner is not None:
            return None
        self.owner = key
        return Lease(self, key)


class Claim338Tests(unittest.TestCase):
    def controls(self):
        return dict(ready=lambda: True, current=lambda: True,
                    stop=lambda: False, revoked=lambda: False)

    def test_nested_run_gate_is_busy_without_second_ready_or_read(self):
        clock = FakeClock()
        observer = ClaimObserver()
        window = GateWindow(5_000_000)
        nested_results = []
        outer_inspections = []

        def outer_inspect():
            outer_inspections.append(clock.now)
            nested = run_gate(
                window, observer, lambda: (False, "0", completion()), lambda path: path,
                **self.controls(), clock=clock,
                select_fn=lambda *_args: self.fail("nested select"),
                read_fn=lambda *_args: self.fail("nested read"), sleep_fn=clock.sleep)
            nested_results.append(nested)
            return True, None, completion()

        outer = run_gate(window, observer, outer_inspect, lambda path: path,
                         **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(outer["status"], "ready")
        self.assertEqual(len(nested_results), 1)
        self.assertEqual(nested_results[0]["status"], "busy")
        self.assertNotEqual(nested_results[0]["status"], "ready")
        self.assertEqual(nested_results[0]["wake"], "unused")
        self.assertEqual(observer.claims, [])
        self.assertEqual(outer_inspections, [0])

        reentry = run_gate(
            window, observer, lambda: self.fail("completed window reinspected"),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(clock.sleeps, [0.005])

    def test_cancelled_error_consumes_rethrows_and_releases_window(self):
        clock = FakeClock()
        window = GateWindow(5_000_000)

        def cancelled():
            raise asyncio.CancelledError("synthetic cancellation")

        with self.assertRaises(asyncio.CancelledError):
            run_gate(window, None, cancelled, lambda path: path,
                     **self.controls(), clock=clock, sleep_fn=clock.sleep)
        reentry = run_gate(
            window, None, lambda: self.fail("cancelled window reinspected"),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "spent")
        self.assertNotEqual(reentry["status"], "busy")
        self.assertNotEqual(reentry["status"], "ready")
        self.assertEqual(clock.sleeps, [])

    def test_direct_gate_wait_claim_failure_and_cancel_are_final(self):
        for error in (RuntimeError("claim failed"), asyncio.CancelledError("claim cancelled")):
            with self.subTest(error=type(error).__name__):
                clock = FakeClock()
                observer = ClaimObserver(error)
                window = GateWindow(5_000_000)
                with self.assertRaises(type(error)):
                    gate_wait(observer, "0", window, clock=clock, sleep_fn=clock.sleep)
                reentry = run_gate(
                    window, observer, lambda: self.fail("failed direct wait reopened"),
                    lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
                self.assertEqual(reentry["status"], "spent")
                self.assertNotEqual(reentry["status"], "busy")
                self.assertNotEqual(reentry["status"], "ready")
                self.assertEqual(observer.claims, ["0"])
                self.assertEqual(clock.sleeps, [])

    def test_direct_gate_wait_fallback_and_fresh_window(self):
        clock = FakeClock()
        observer = ClaimObserver()
        window = GateWindow(5_000_000)

        def failed_select(*_args):
            raise OSError("synthetic descriptor failure")

        direct = gate_wait(observer, "0", window, clock=clock,
                           select_fn=failed_select, sleep_fn=clock.sleep)
        self.assertEqual(direct, ("fallback", "OSError"))
        self.assertEqual(clock.sleeps, [0.005])
        reentry = run_gate(
            window, observer, lambda: self.fail("fallback window reinspected"),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(clock.sleeps, [0.005])

        fresh = run_gate(
            GateWindow(10_000_000), None, lambda: (True, None, completion()),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(fresh["status"], "ready")

    def test_internal_wait_shares_outer_owner(self):
        clock = FakeClock()
        observer = ClaimObserver()
        window = GateWindow(5_000_000)
        inspections = iter(((False, "0", completion()), (True, None, completion())))
        calls = []

        def selected(*_args):
            calls.append("select")
            clock.now = 1_000_000
            return [11], [], []

        def read(*_args):
            calls.append("read")
            return event()

        first = run_gate(window, observer, lambda: next(inspections), lambda path: path,
                         **self.controls(), clock=clock, select_fn=selected,
                         read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(first["status"], "ready")
        self.assertEqual(first["wake"], "notified")
        self.assertEqual(calls, ["select", "read"])
        self.assertEqual(observer.claims, ["0"])

        reentry = run_gate(
            window, observer, lambda: self.fail("completed window reinspected"),
            lambda path: path, **self.controls(), clock=clock, sleep_fn=clock.sleep)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(clock.sleeps, [0.004])

    def test_report_records_ownership_scope_and_table_correction(self):
        report = json.loads((REPO / "reports" / "claim338-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "claim338.v1")
        self.assertEqual(report["task_id"], "NEURO-CLAIM338-20261224")
        self.assertEqual(report["base_commit"],
                         "12cfd769346e1de3caf71e39156225e611ea6154")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["previous_reports_changed"])
        self.assertFalse(report["real_inotify_used"])
        self.assertTrue(report["single_thread_only"])
        self.assertFalse(report["multithread_guarantee"])
        self.assertTrue(report["internal_wait_shares_owner"])
        self.assertTrue(report["cancelled_error_consumes_window"])
        self.assertEqual(report["terminal332_table_correction"]["actual_rows"], 12)
        self.assertFalse(report["terminal332_table_correction"]["previous_report_modified"])


if __name__ == "__main__":
    unittest.main()
