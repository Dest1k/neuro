# SPDX-License-Identifier: MIT
"""Deterministic EDGE345 snapshot/notification reconciliation scenarios."""
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "wake_gate324"))
sys.path.insert(0, str(HERE))
from wake_gate324 import GateWindow, IN_IGNORED, IN_MODIFY, IN_UNMOUNT
from edge345 import run_edge


def event(mask=IN_MODIFY):
    return struct.pack("=iIII", 11, mask, 0, 0)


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


class FakeObserver:
    def __init__(self, clock):
        self.clock = clock
        self.pending = False
        self.ready = False
        self.owner = None
        self.prepared = 0
        self.order = []
        self.events = []
        self.handlers = []
        self.refill = False
        self.claims = []
        self.select_calls = 0
        self.read_calls = 0
        self.ack_reads = 0

    def prepare(self):
        self.prepared += 1
        self.order.append("prepare")

    def claim(self, key):
        if not self.prepared:
            raise AssertionError("claim before prepare")
        self.claims.append(key)
        if self.owner is not None or self.pending or self.ready:
            return None
        self.owner = key
        return Lease(self, key)

    def select(self, _fds, _write, _except, timeout):
        self.select_calls += 1
        if self.events:
            return [11], [], []
        if self.handlers:
            return self.handlers.pop(0)()
        self.clock.now += round(timeout * 1e9)
        return [], [], []

    def read(self, _fd, _size):
        self.read_calls += 1
        if not self.events:
            raise AssertionError("event queue underflow")
        raw = self.events.pop(0)
        if self.refill:
            self.events.append(raw)
        return raw

    def wait(self):
        self.ack_reads += 1
        raise AssertionError("next ACK consumer must not be called")


class ProgressModel:
    def __init__(self, observer):
        self.observer = observer
        self.values = {"0": b"10\n", "1": b"11\n", "2": b"11\n", "3": b"11\n"}
        self.captured = None
        self.inspections = 0
        self.probes = 0
        self.on_snapshot = None
        self.on_probe = None

    def inspect(self):
        self.inspections += 1
        self.observer.order.append("inspect")
        captured = {}
        for key, value in self.values.items():
            captured[key] = value
            if key == "0" and self.on_snapshot is not None:
                hook = self.on_snapshot
                self.on_snapshot = None
                hook()
        self.captured = captured
        ready = all(value == b"11\n" for value in captured.values())
        stalled = next((key for key, value in captured.items() if value != b"11\n"), None)
        complete = {key: value.endswith(b"\n") for key, value in captured.items()}
        return ready, stalled, complete

    def versions(self):
        return dict(self.captured)

    def read_version(self, key):
        self.probes += 1
        if self.on_probe is not None:
            hook = self.on_probe
            self.on_probe = None
            hook()
        return self.values[key]

    @property
    def rank_reads(self):
        return self.inspections * 4 + self.probes


class Edge345Tests(unittest.TestCase):
    def case(self):
        clock = FakeClock()
        observer = FakeObserver(clock)
        model = ProgressModel(observer)
        return clock, observer, model

    def controls(self):
        return dict(ready=lambda: True, current=lambda: True,
                    stop=lambda: False, revoked=lambda: False)

    def execute(self, clock, observer, model, window=None, **overrides):
        controls = self.controls()
        controls.update(overrides)
        return run_edge(
            window or GateWindow(5_000_000), observer, model.inspect, model.versions,
            model.read_version, str, **controls, clock=clock,
            select_fn=observer.select, read_fn=observer.read, sleep_fn=clock.sleep)

    def publish(self, observer, model, at_ns, value, raw=None):
        def handler():
            observer.clock.now = at_ns
            model.values["0"] = value
            observer.events.append(raw or event())
            return [11], [], []
        return handler

    def test_before_snapshot_stale_event_and_cost_comparison(self):
        clock, observer, model = self.case()
        observer.events.append(event())
        observer.handlers.append(self.publish(observer, model, 1_000_000, b"11\n"))
        window = GateWindow(5_000_000)
        result = self.execute(clock, observer, model, window)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(clock.now, 1_000_000)
        self.assertEqual(result["events"], 2)
        self.assertEqual(result["inspections"], 2)
        self.assertEqual(result["probes"], 2)
        self.assertEqual(model.rank_reads, 10)
        self.assertEqual(observer.order[:2], ["prepare", "inspect"])
        self.assertEqual(observer.ack_reads, 0)

        event_rank_reads = model.rank_reads
        reentry = self.execute(clock, observer, model, window)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(model.inspections, 2)
        self.assertEqual(observer.read_calls, 2)
        self.assertEqual(clock.now, 5_000_000)
        fresh = self.execute(clock, observer, model, GateWindow(10_000_000))
        self.assertEqual(fresh["status"], "ready")

        poll_clock, _poll_observer, poll_model = self.case()
        ready, _stalled, _complete = poll_model.inspect()
        self.assertFalse(ready)
        snapshot = poll_model.versions()
        poll_clock.now = 1_000_000
        poll_model.values["0"] = b"11\n"
        self.assertNotEqual(poll_model.read_version("0"), snapshot["0"])
        ready, _stalled, _complete = poll_model.inspect()
        self.assertTrue(ready)
        self.assertEqual(poll_model.rank_reads, 9)
        self.assertEqual(poll_model.inspections, 2)
        self.assertEqual(poll_model.probes, 1)
        self.assertGreater(event_rank_reads, poll_model.rank_reads)

    def test_write_during_snapshot_is_rechecked_before_wait(self):
        clock, observer, model = self.case()
        model.on_snapshot = lambda: model.values.__setitem__("0", b"11\n")
        observer.events.append(event())
        result = self.execute(clock, observer, model)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(clock.now, 0)
        self.assertEqual(result["events"], 1)
        self.assertEqual(result["inspections"], 2)
        self.assertEqual(result["probes"], 1)

    def test_write_after_snapshot_wakes_original_deadline(self):
        clock, observer, model = self.case()
        observer.handlers.append(self.publish(observer, model, 1_000_000, b"11\n"))
        result = self.execute(clock, observer, model)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(clock.now, 1_000_000)
        self.assertLessEqual(clock.now, 5_000_000)
        self.assertEqual(result["events"], 1)

    def test_coalesced_events_are_one_reconciliation(self):
        clock, observer, model = self.case()
        model.on_snapshot = lambda: model.values.__setitem__("0", b"11\n")
        observer.events.append(event() * 8)
        result = self.execute(clock, observer, model)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["events"], 1)
        self.assertEqual(observer.read_calls, 1)
        self.assertEqual(result["inspections"], 2)

    def test_partial_line_waits_for_lf_without_new_window(self):
        clock, observer, model = self.case()
        observer.events.append(event())
        observer.handlers.extend((
            self.publish(observer, model, 0, b"11"),
            self.publish(observer, model, 1_000_000, b"11\n")))
        result = self.execute(clock, observer, model)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(clock.now, 1_000_000)
        self.assertEqual(result["events"], 3)
        self.assertEqual(result["inspections"], 3)
        self.assertEqual(result["probes"], 3)
        self.assertLessEqual(result["events"], 4)

    def test_source_loss_and_mixed_batch_fail_closed(self):
        for raw in (event(IN_IGNORED), event(IN_UNMOUNT), event() + event(IN_IGNORED)):
            with self.subTest(raw=raw):
                clock, observer, model = self.case()
                observer.events.append(raw)
                result = self.execute(clock, observer, model)
                self.assertEqual(result["status"], "fallback")
                self.assertEqual(result["error"], "source-lost")
                self.assertEqual(result["probes"], 0)
                self.assertEqual(clock.sleeps, [0.005])
                self.assertEqual(observer.ack_reads, 0)

    def test_callback_past_deadline_and_revocation_priority(self):
        for callback in ("inspect", "probe"):
            with self.subTest(callback=callback):
                clock, observer, model = self.case()
                if callback == "inspect":
                    model.values["0"] = b"11\n"
                    model.on_snapshot = lambda: setattr(clock, "now", 6_000_000)
                else:
                    observer.events.append(event())
                    model.on_probe = lambda: setattr(clock, "now", 6_000_000)
                result = self.execute(clock, observer, model)
                self.assertEqual(result["status"], "timeout")
                self.assertNotEqual(result["status"], "ready")

        clock, observer, model = self.case()
        flags = {"stop": False, "revoked": False}
        model.values["0"] = b"11\n"
        model.on_snapshot = lambda: flags.__setitem__("revoked", True)
        result = self.execute(clock, observer, model,
                          stop=lambda: flags["stop"], revoked=lambda: flags["revoked"])
        self.assertEqual(result["status"], "revoked")
        self.assertNotEqual(result["status"], "ready")

    def test_initial_stop_revoke_precede_prepare(self):
        for terminal in ("stop", "revoked"):
            with self.subTest(terminal=terminal):
                clock, observer, model = self.case()
                result = self.execute(clock, observer, model,
                                  stop=lambda: terminal == "stop",
                                  revoked=lambda: terminal == "revoked")
                self.assertEqual(result["status"], terminal)
                self.assertEqual(observer.prepared, 0)
                self.assertEqual(model.inspections, 0)
                self.assertEqual(clock.sleeps, [])

    def test_stale_event_budget_prevents_active_loop(self):
        clock, observer, model = self.case()
        observer.events.append(event())
        observer.refill = True
        result = self.execute(clock, observer, model)
        self.assertEqual(result["status"], "fallback")
        self.assertEqual(result["error"], "reconcile-budget")
        self.assertEqual(result["events"], 4)
        self.assertEqual(result["inspections"], 1)
        self.assertEqual(result["probes"], 4)
        self.assertEqual(observer.select_calls, 4)
        self.assertEqual(clock.sleeps, [0.005])
        self.assertEqual(clock.now, 5_000_000)

        clock, observer, model = self.case()
        with self.assertRaises(TypeError):
            self.execute(clock, observer, model, max_events=5)
        self.assertEqual(observer.prepared, 0)
        self.assertEqual(model.inspections, 0)

    def test_report_records_boundaries_and_read_costs(self):
        report = json.loads((REPO / "reports" / "edge345-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "edge345.v1")
        self.assertEqual(report["task_id"], "NEURO-EDGE345-20261224")
        self.assertEqual(report["base_commit"],
                         "1189bc158bc1d901d4833526e4cf60bfe52d0227")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["queue333_repeated"])
        self.assertFalse(report["real_inotify_used"])
        self.assertEqual(report["cost_comparison"]["event_rank_reads"], 10)
        self.assertEqual(report["cost_comparison"]["bounded_poll_rank_reads"], 9)
        self.assertEqual(report["max_event_reconciliations"], 4)
        self.assertTrue(report["external_admission_check_required"])
        self.assertTrue(report["single_thread_only"])


if __name__ == "__main__":
    unittest.main()
