# SPDX-License-Identifier: MIT
"""Deterministic ONESHOT349 three-way timing and read-cost contracts."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "wake_gate324"))
sys.path.insert(0, str(HERE))
from wake_gate324 import GateWindow
from oneshot349 import run_one


def write(at_ns, key, value):
    return at_ns, lambda timeline: timeline.values.__setitem__(key, value)


def flag(at_ns, name):
    return at_ns, lambda timeline: setattr(timeline, name, True)


class Timeline:
    def __init__(self, events=(), full_cost_ns=0, probe_cost_ns=0):
        self.now = 0
        self.events = sorted(events, key=lambda item: item[0])
        self.full_cost_ns = full_cost_ns
        self.probe_cost_ns = probe_cost_ns
        self.values = {"0": b"10\n", "1": b"11\n", "2": b"11\n", "3": b"11\n"}
        self.captured = None
        self.inspections = 0
        self.probes = 0
        self.sleeps = []
        self.ready_flag = True
        self.current_flag = True
        self.stop_flag = False
        self.revoked_flag = False
        self.on_inspect = None

    def _advance(self, delta_ns):
        target = self.now + delta_ns
        for at_ns, action in self.events:
            if self.now < at_ns <= target:
                self.now = at_ns
                action(self)
        self.now = target

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self._advance(round(seconds * 1e9))

    def inspect(self):
        self.inspections += 1
        self.captured = dict(self.values)
        if self.on_inspect is not None:
            self.on_inspect()
        self._advance(self.full_cost_ns)
        captured = self.captured
        ready = all(value == b"11\n" for value in captured.values())
        stalled = next((key for key, value in captured.items() if value != b"11\n"), None)
        complete = {key: value.endswith(b"\n") for key, value in captured.items()}
        return ready, stalled, complete

    def versions(self):
        return dict(self.captured)

    def read_version(self, key):
        self.probes += 1
        value = self.values[key]
        self._advance(self.probe_cost_ns)
        return value

    @property
    def rank_reads(self):
        return self.inspections * 4 + self.probes


class Oneshot349Tests(unittest.TestCase):
    def execute(self, timeline, window=None, checkpoint_ns=2_000_000, mode="full",
                ready=None, current=None, stop=None, revoked=None):
        if ready is None:
            ready = lambda: timeline.ready_flag
        if current is None:
            current = lambda: timeline.current_flag
        if stop is None:
            stop = lambda: timeline.stop_flag
        if revoked is None:
            revoked = lambda: timeline.revoked_flag
        return run_one(
            window or GateWindow(5_000_000), timeline.inspect, timeline.versions,
            timeline.read_version, str, checkpoint_ns=checkpoint_ns, mode=mode,
            ready=ready, current=current, stop=stop, revoked=revoked,
            clock=lambda: timeline.now, sleep_fn=timeline.sleep)

    def test_three_way_positive_checkpoint_and_no_second_early_exit(self):
        events = (write(1_000_000, "0", b"11\n"),)
        full_timeline = Timeline(events)
        full_window = GateWindow(5_000_000)
        full = self.execute(full_timeline, full_window)
        self.assertEqual(full["status"], "ready")
        self.assertEqual(full_timeline.now, 2_000_000)
        self.assertEqual(full["rank_reads"], 8)
        self.assertEqual(full["inspections"], 2)

        reentry = self.execute(full_timeline, full_window)
        self.assertEqual(reentry["status"], "spent")
        self.assertEqual(full_timeline.inspections, 2)
        self.assertEqual(full_timeline.now, 5_000_000)
        fresh = self.execute(full_timeline, GateWindow(10_000_000))
        self.assertEqual(fresh["status"], "ready")

        probe_timeline = Timeline(events)
        probe = self.execute(probe_timeline, mode="probe")
        self.assertEqual(probe["status"], "ready")
        self.assertEqual(probe_timeline.now, 2_000_000)
        self.assertEqual(probe["rank_reads"], 9)
        self.assertEqual(probe["probes"], 1)

        wait_timeline = Timeline(events)
        wait = self.execute(wait_timeline, mode="wait")
        self.assertEqual(wait["status"], "ready")
        self.assertEqual(wait_timeline.now, 5_000_000)
        self.assertEqual(wait["rank_reads"], 8)
        self.assertEqual(wait["inspections"], 2)
        self.assertEqual(full_timeline.now, 5_000_000)

    def test_negative_checkpoint_and_phase_sensitivity(self):
        events = (write(3_000_000, "0", b"11\n"),)
        expected = {"full": 12, "probe": 9, "wait": 8}
        for mode, rank_reads in expected.items():
            with self.subTest(mode=mode):
                timeline = Timeline(events)
                result = self.execute(timeline, mode=mode)
                self.assertEqual(result["status"], "ready")
                self.assertEqual(timeline.now, 5_000_000)
                self.assertEqual(result["rank_reads"], rank_reads)
                self.assertEqual(result["inspections"], 3 if mode == "full" else 2)

        for checkpoint, ready_ns, reads in ((0, 5_000_000, 12),
                                            (1_000_000, 1_000_000, 8),
                                            (2_000_000, 2_000_000, 8),
                                            (4_000_000, 4_000_000, 8)):
            with self.subTest(checkpoint=checkpoint):
                timeline = Timeline((write(1_000_000, "0", b"11\n"),))
                result = self.execute(timeline, checkpoint_ns=checkpoint)
                self.assertEqual(result["status"], "ready")
                self.assertEqual(timeline.now, ready_ns)
                self.assertEqual(result["rank_reads"], reads)

    def test_lf_after_checkpoint_has_no_second_early_exit(self):
        events = (write(1_000_000, "0", b"11"), write(3_000_000, "0", b"11\n"))
        for mode, reads in (("full", 12), ("probe", 13), ("wait", 8)):
            with self.subTest(mode=mode):
                timeline = Timeline(events)
                result = self.execute(timeline, mode=mode)
                self.assertEqual(result["status"], "ready")
                self.assertEqual(timeline.now, 5_000_000)
                self.assertEqual(result["rank_reads"], reads)
                self.assertEqual(len(timeline.sleeps), 2 if mode != "wait" else 1)

    def test_probe_change_while_other_rank_stalls_wastes_full_check(self):
        events = (write(1_000_000, "0", b"11\n"), write(4_000_000, "1", b"11\n"))
        for mode, reads in (("full", 12), ("probe", 13), ("wait", 8)):
            with self.subTest(mode=mode):
                timeline = Timeline(events)
                timeline.values["1"] = b"10\n"
                result = self.execute(timeline, mode=mode)
                self.assertEqual(result["status"], "ready")
                self.assertEqual(timeline.now, 5_000_000)
                self.assertEqual(result["rank_reads"], reads)

    def test_long_callbacks_miss_phase_and_expire(self):
        timeline = Timeline((write(1_000_000, "0", b"11\n"),), full_cost_ns=4_000_000)
        result = self.execute(timeline)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(timeline.now, 9_000_000)
        self.assertFalse(result["checkpoint_done"])
        self.assertEqual(result["inspections"], 2)

        timeline = Timeline(full_cost_ns=6_000_000)
        timeline.values["0"] = b"11\n"
        result = self.execute(timeline)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(timeline.now, 6_000_000)
        self.assertEqual(result["inspections"], 1)

    def test_fresh_stop_and_revoke_win_after_sleep(self):
        for terminal in ("stop_flag", "revoked_flag"):
            with self.subTest(terminal=terminal):
                timeline = Timeline((flag(1_000_000, terminal),))
                result = self.execute(timeline)
                self.assertEqual(result["status"], terminal.removesuffix("_flag"))
                self.assertEqual(result["inspections"], 1)
                self.assertEqual(result["rank_reads"], 4)
                self.assertEqual(timeline.now, 2_000_000)

    def test_current_loss_during_inspect_closes_window(self):
        timeline = Timeline()
        timeline.on_inspect = lambda: setattr(timeline, "current_flag", False)
        window = GateWindow(5_000_000)
        with self.assertRaisesRegex(RuntimeError, "current"):
            self.execute(timeline, window)
        self.assertEqual(window._result, ("callback-error", "RuntimeError"))
        timeline.values["0"] = b"11\n"
        reentry = self.execute(timeline, window, current=lambda: True)
        self.assertEqual(reentry["status"], "spent")
        self.assertNotEqual(reentry["status"], "ready")
        self.assertEqual(timeline.inspections, 1)
        self.assertEqual(timeline.sleeps, [])

    def test_error_does_not_replace_previous_terminal_result(self):
        timeline = Timeline()
        timeline.stop_flag = True
        window = GateWindow(5_000_000)
        first = self.execute(timeline, window)
        self.assertEqual(first["status"], "stop")
        self.assertEqual(window._result, ("stop", None))

        def failed_stop():
            raise RuntimeError("fresh stop callback")

        with self.assertRaisesRegex(RuntimeError, "fresh stop"):
            self.execute(timeline, window, stop=failed_stop)
        self.assertEqual(window._result, ("stop", None))
        timeline.stop_flag = False
        timeline.values["0"] = b"11\n"
        reentry = self.execute(timeline, window)
        self.assertEqual(reentry["status"], "spent")
        self.assertNotEqual(reentry["status"], "ready")
        self.assertEqual(timeline.sleeps, [])

    def test_report_contains_costs_phase_and_terminal_boundaries(self):
        report = json.loads((REPO / "reports" / "oneshot349-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "oneshot349.v1")
        self.assertEqual(report["task_id"], "NEURO-ONESHOT349-20261224")
        self.assertEqual(report["base_commit"],
                         "067d416f119fda157f147d97133549c997550bd0")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["real_inotify_used"])
        self.assertFalse(report["prior_experiments_repeated"])
        self.assertTrue(report["external_admission_check_required"])
        self.assertTrue(report["single_thread_only"])
        self.assertEqual(report["positive_checkpoint"]["full_rank_reads"], 8)
        self.assertEqual(report["positive_checkpoint"]["probe_rank_reads"], 9)
        self.assertEqual(report["positive_checkpoint"]["wait_return_ns"], 5_000_000)
        self.assertTrue(report["error_contract"]["terminal_error_preserves_previous_result"])


if __name__ == "__main__":
    unittest.main()
