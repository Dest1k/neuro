# SPDX-License-Identifier: MIT
"""Independent collapsed-phase observations without inference or user data."""
import os
from pathlib import Path
import secrets
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotAdapter, SnapshotReader
from shadow254 import shadow_report
from test_phase250 import iteration, scheduler

GENERATION = 0x254


class Shadow254Tests(unittest.TestCase):
    def setUp(self):
        self.channel = f"shadow254-{os.getpid()}-{secrets.token_hex(6)}"
        self.now = [1_000_000]
        self.reader = SnapshotReader(self.channel, GENERATION,
                                     clock=lambda: self.now[0])
        self.addCleanup(self.reader.close)
        self.writer = SnapshotAdapter(self.channel, GENERATION,
                                      clock=lambda: self.now[0])
        self.addCleanup(self.writer.close)

    def publish(self, scheduler_stats, iteration_stats=None):
        self.assertTrue(self.writer.record(scheduler_stats, iteration_stats))
        self.now[0] += 1_000

    def collapsed_sequence(self):
        self.publish(scheduler(0, running=1, context_requests=1), iteration())
        self.publish(scheduler(1, running=1, context_requests=1,
                               generation_requests=1), iteration())
        self.publish(scheduler(2, running=1, generation_requests=1), iteration())
        self.publish(None, None)
        self.publish(scheduler(3, dummy=True), None)

    def test_all_collapsed_statuses_are_available_to_the_observer(self):
        self.collapsed_sequence()
        result = self.reader.read()
        self.assertTrue(result.valid, result.error)
        self.assertEqual(result.snapshot.kind, "details:no_timestamp")
        self.assertEqual(len(result.observations), 5)

    def test_report_counts_hidden_statuses_without_inventing_phases(self):
        self.collapsed_sequence()
        result = self.reader.read()
        report = shadow_report([result])
        self.assertEqual(report["total_statuses"], 5)
        self.assertEqual(report["collapsed_statuses"], 4)
        self.assertEqual(report["collapsed_fraction"], .8)
        self.assertEqual(report["max_collapsed_in_read"], 4)
        self.assertEqual(report["max_collapsed_span_ns"], 4_000)
        self.assertEqual(report["max_collapsed_run_of_kind"], 3)
        self.assertEqual(report["hidden_transitions"], 4)
        self.assertEqual(report["never_delivered_kinds"], ["empty:no_stats", "snapshot"])
        self.assertEqual(report["never_delivered_categories"],
                         ["decode", "empty:no_stats", "mixed", "prefill"])
        self.assertEqual(report["collapsed_by_kind"], {"empty:no_stats": 1, "snapshot": 3})
        self.assertEqual(report["frontend_lag"]["count"], 3)
        self.assertEqual(report["missing_timing_kinds"],
                         ["details:no_timestamp", "empty:no_stats"])

    def test_run_includes_the_last_observation(self):
        self.publish(scheduler(0, running=1, generation_requests=1), iteration())
        self.publish(scheduler(1, running=1, generation_requests=1), iteration())
        report = shadow_report([self.reader.read()])
        self.assertEqual(report["max_collapsed_run_of_kind"], 2)
        self.assertEqual(report["collapsed_by_kind"], {"snapshot": 1})

    def test_cached_snapshot_is_not_counted_twice(self):
        self.collapsed_sequence()
        first = self.reader.read()
        cached = self.reader.read()
        self.assertEqual(cached.observations, ())
        report = shadow_report([first, cached])
        self.assertEqual(report["total_statuses"], 5)
        self.assertEqual(report["cached_reads"], 1)
        self.assertEqual(report["no_data_reads"], 0)
        with self.assertRaises(ValueError):
            shadow_report([first, first])

    def test_no_data_and_generation_failure_are_not_phases(self):
        empty = self.reader.read()
        self.assertEqual(empty.error, "no_data")
        self.assertEqual(shadow_report([empty])["no_data_reads"], 1)

        self.publish(scheduler(0, running=1, generation_requests=1), iteration())
        valid = self.reader.read()
        self.assertTrue(valid.valid)
        other = SnapshotAdapter(self.channel, GENERATION + 1)
        self.addCleanup(other.close)
        other.record(scheduler(1, running=1, generation_requests=1), iteration())
        failed = self.reader.read()
        self.assertEqual(failed.error, "integrity")
        self.assertEqual(failed.observations, ())
        report = shadow_report([valid, failed])
        self.assertEqual(report["total_statuses"], 1)
        self.assertEqual(report["errors"], {"integrity": 1})


if __name__ == "__main__":
    unittest.main()
