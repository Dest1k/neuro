# SPDX-License-Identifier: MIT
"""Deterministic BUDGET352 post-sleep versus start-to-start intervals."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from budget352 import run_interval


def write(at_ns, key, value):
    return at_ns, lambda timeline: timeline.values.__setitem__(key, value)


def flag(at_ns, name):
    return at_ns, lambda timeline: setattr(timeline, name, True)


def lose_current(at_ns):
    return at_ns, lambda timeline: setattr(timeline, "current_flag", False)


class Timeline:
    def __init__(self, events=(), full_cost_ns=0, control_cost_ns=0, sleep_late_ns=0):
        self.now = 0
        self.events = sorted(events, key=lambda item: item[0])
        self.full_cost_ns = full_cost_ns
        self.control_cost_ns = control_cost_ns
        self.sleep_late_ns = sleep_late_ns
        self.values = {"0": b"10\n", "1": b"11\n", "2": b"11\n", "3": b"11\n"}
        self.ready_flag = True
        self.current_flag = True
        self.stop_flag = False
        self.revoked_flag = False
        self.inspections = 0
        self.busy_ns = 0
        self.sleep_ns = 0
        self.ack_reads = 0

    def _advance(self, delta_ns):
        target = self.now + delta_ns
        for at_ns, action in self.events:
            if self.now < at_ns <= target:
                self.now = at_ns
                action(self)
        self.now = target

    def inspect(self):
        self.inspections += 1
        captured = dict(self.values)
        self.busy_ns += self.full_cost_ns
        self._advance(self.full_cost_ns)
        return all(value == b"11\n" for value in captured.values())

    def ready(self):
        self.busy_ns += self.control_cost_ns
        self._advance(self.control_cost_ns)
        return self.ready_flag

    def current(self):
        self.busy_ns += self.control_cost_ns
        self._advance(self.control_cost_ns)
        return self.current_flag

    def stop(self):
        return self.stop_flag

    def revoked(self):
        return self.revoked_flag

    def sleep(self, seconds):
        elapsed_ns = round(seconds * 1e9) + self.sleep_late_ns
        self.sleep_ns += elapsed_ns
        self._advance(elapsed_ns)


class Budget352Tests(unittest.TestCase):
    def execute(self, timeline, mode, horizon_ns=20_000_000):
        return run_interval(timeline, mode=mode, horizon_ns=horizon_ns)

    def test_same_pair_start_to_start_saves_parse_time(self):
        events = (write(4_000_000, "0", b"11\n"),)
        post = self.execute(Timeline(events, full_cost_ns=2_000_000), "post-sleep")
        start = self.execute(Timeline(events, full_cost_ns=2_000_000), "start-to-start")
        self.assertEqual((post["status"], post["now"]), ("ready", 9_000_000))
        self.assertEqual((start["status"], start["now"]), ("ready", 7_000_000))
        self.assertEqual(post["starts"], [0, 7_000_000])
        self.assertEqual(start["starts"], [0, 5_000_000])
        self.assertEqual(post["inspections"], start["inspections"])
        self.assertEqual(post["rank_reads"], start["rank_reads"])
        self.assertEqual(post["now"] - start["now"], 2_000_000)

    def test_phase_counterexample_costs_extra_snapshot(self):
        events = (write(6_000_000, "0", b"11\n"),)
        post = self.execute(Timeline(events, full_cost_ns=2_000_000), "post-sleep")
        start = self.execute(Timeline(events, full_cost_ns=2_000_000), "start-to-start")
        self.assertEqual((post["status"], post["now"]), ("ready", 9_000_000))
        self.assertEqual((start["status"], start["now"]), ("ready", 12_000_000))
        self.assertEqual(post["inspections"], 2)
        self.assertEqual(start["inspections"], 3)
        self.assertEqual(post["rank_reads"], 8)
        self.assertEqual(start["rank_reads"], 12)
        self.assertGreater(start["now"], post["now"])

    def test_zero_parse_cost_has_identical_schedule(self):
        events = (write(4_000_000, "0", b"11\n"),)
        post = self.execute(Timeline(events), "post-sleep")
        start = self.execute(Timeline(events), "start-to-start")
        self.assertEqual(post["now"], start["now"])
        self.assertEqual(post["starts"], start["starts"])
        self.assertEqual(post["inspections"], start["inspections"])
        self.assertEqual(post["busy_ns"], start["busy_ns"])

    def test_slow_parse_has_no_short_cycle(self):
        events = (write(4_000_000, "0", b"11\n"),)
        post = self.execute(Timeline(events, full_cost_ns=6_000_000), "post-sleep")
        start = self.execute(Timeline(events, full_cost_ns=6_000_000), "start-to-start")
        self.assertEqual((post["status"], post["now"]), ("ready", 17_000_000))
        self.assertEqual((start["status"], start["now"]), ("ready", 12_000_000))
        self.assertEqual(start["starts"], [0, 6_000_000])
        self.assertEqual(start["sleep_ns"], 0)
        self.assertEqual(post["starts"], [0, 11_000_000])
        self.assertEqual(post["inspections"], start["inspections"])

    def test_sleep_lateness_moves_absolute_times_not_pair_delta(self):
        events = (write(4_000_000, "0", b"11\n"),)
        kwargs = dict(full_cost_ns=2_000_000, sleep_late_ns=2_000_000)
        post = self.execute(Timeline(events, **kwargs), "post-sleep")
        start = self.execute(Timeline(events, **kwargs), "start-to-start")
        self.assertEqual((post["status"], post["now"]), ("ready", 11_000_000))
        self.assertEqual((start["status"], start["now"]), ("ready", 9_000_000))
        self.assertEqual(post["starts"], [0, 9_000_000])
        self.assertEqual(start["starts"], [0, 7_000_000])
        self.assertEqual(post["now"] - start["now"], 2_000_000)
        self.assertEqual(post["inspections"], start["inspections"])

    def test_fixed_horizon_frequency_and_cpu_are_not_pair_equality(self):
        post = self.execute(Timeline(full_cost_ns=2_000_000), "post-sleep",
                            horizon_ns=12_000_000)
        start = self.execute(Timeline(full_cost_ns=2_000_000), "start-to-start",
                             horizon_ns=12_000_000)
        self.assertEqual(post["starts"], [0, 7_000_000])
        self.assertEqual(start["starts"], [0, 5_000_000, 10_000_000])
        self.assertEqual(post["inspections"], 2)
        self.assertEqual(start["inspections"], 3)
        self.assertEqual(post["rank_reads"], 8)
        self.assertEqual(start["rank_reads"], 12)
        self.assertEqual(post["busy_ns"], 4_000_000)
        self.assertEqual(start["busy_ns"], 6_000_000)
        self.assertNotEqual(post["inspections"], start["inspections"])

    def test_control_callback_cost_shifts_starts_not_pair_delta(self):
        events = (write(4_000_000, "0", b"11\n"),)
        kwargs = dict(full_cost_ns=2_000_000, control_cost_ns=1_000_000)
        post = self.execute(Timeline(events, **kwargs), "post-sleep")
        start = self.execute(Timeline(events, **kwargs), "start-to-start")
        self.assertEqual(post["starts"], [2_000_000, 11_000_000])
        self.assertEqual(start["starts"], [2_000_000, 9_000_000])
        self.assertEqual((post["status"], post["now"]), ("ready", 13_000_000))
        self.assertEqual((start["status"], start["now"]), ("ready", 11_000_000))
        self.assertEqual(post["busy_ns"], start["busy_ns"])
        self.assertEqual(post["now"] - start["now"], 2_000_000)

    def test_stop_revoke_current_and_ack_boundary(self):
        for name, status in (("stop_flag", "stop"), ("revoked_flag", "revoked"),
                             ("current_flag", "current-lost")):
            with self.subTest(name=name):
                if name == "current_flag":
                    events = (lose_current(1_000_000),)
                    setup = lambda timeline: None
                else:
                    events = (flag(1_000_000, name),)
                    setup = lambda timeline: None
                post_timeline = Timeline(events, full_cost_ns=2_000_000)
                start_timeline = Timeline(events, full_cost_ns=2_000_000)
                setup(post_timeline)
                setup(start_timeline)
                post = self.execute(post_timeline, "post-sleep")
                start = self.execute(start_timeline, "start-to-start")
                self.assertEqual(post["status"], status)
                self.assertEqual(start["status"], status)
                self.assertEqual(post["now"], 7_000_000)
                self.assertEqual(start["now"], 5_000_000)
                self.assertEqual(post["inspections"], start["inspections"])
                self.assertEqual(post_timeline.ack_reads, 0)
                self.assertEqual(start_timeline.ack_reads, 0)

    def test_report_separates_source_facts_and_model_limits(self):
        report = json.loads((REPO / "reports" / "budget352-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "budget352.v1")
        self.assertEqual(report["task_id"], "NEURO-BUDGET352-20261224")
        self.assertEqual(report["base_commit"],
                         "648701212150f8237a4baaa389568514e5b54c02")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertFalse(report["real_files_or_inotify_used"])
        self.assertFalse(report["prior_experiments_repeated"])
        self.assertEqual(report["source_facts"]["worker25_sha256"],
                         "26bf528292ec45eac687ef89b1cceefb1cf65ffe6d75ed4e04937a24a51bb4be")
        self.assertFalse(report["source_facts"]["five_ms_is_absolute_deadline"])
        self.assertTrue(report["source_facts"]["live_deployment_unverified"])
        self.assertEqual(report["counterexample"]["post_ready_ns"], 9_000_000)
        self.assertEqual(report["counterexample"]["start_ready_ns"], 12_000_000)
        self.assertTrue(report["external_admission_unchanged"])


if __name__ == "__main__":
    unittest.main()
