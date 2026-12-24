# SPDX-License-Identifier: MIT
"""Independent collapsed-phase observations without inference or user data."""
import os
from itertools import product
from pathlib import Path
import secrets
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import ReadResult, Snapshot, SnapshotAdapter, SnapshotReader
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


class CategoryChangeTests(unittest.TestCase):
    def batch(self, start, labels, generation=1, engine=0):
        data = {"p": (1, 0), "m": (1, 1), "d": (0, 1), "u": (0, 0)}
        items = tuple(Snapshot(generation, seq, engine, seq * 100,
                               {"ctx_requests": data[label][0],
                                "generation_requests": data[label][1]})
                      for seq, label in enumerate(labels, start))
        return ReadResult(items[-1], None, items)

    def counts(self, *results):
        report = shadow_report(results)
        return tuple(report[key] for key in ("category_transitions", "latest_transitions",
                                              "hidden_transitions", "shortcut_transitions"))

    def test_latest_can_show_a_change_inside_a_batch(self):
        first = self.batch(1, "p")
        cached = ReadResult(first.snapshot, None)
        self.assertEqual(self.counts(first, cached, self.batch(2, "pd")), (1, 1, 0, 0))
        self.assertEqual(self.counts(first, self.batch(2, "dp")), (2, 0, 2, 0))
        self.assertEqual(self.counts(first, self.batch(2, "dpd")), (3, 1, 2, 0))

    def test_shortcut_does_not_match_an_unrelated_change(self):
        for middle in ("m", "u"):
            self.assertEqual(self.counts(self.batch(1, "p"), self.batch(2, middle+"d")),
                             (2, 1, 2, 1))
        self.assertEqual(self.counts(self.batch(1, "pmd")), (2, 0, 2, 0))

    def test_no_comparison_across_breaks_or_different_sources(self):
        first = self.batch(1, "p")
        for result in (self.batch(3, "d"), self.batch(2, "d", engine=1),
                       self.batch(2, "d", generation=2)):
            self.assertEqual(self.counts(first, result), (0, 0, 0, 0))
        for error in ("integrity", "no_data"):
            self.assertEqual(self.counts(first, ReadResult(None, error), self.batch(2, "d")),
                             (0, 0, 0, 0))

    def test_reject_inconsistent_batch(self):
        first = self.batch(1, "p")
        last = self.batch(3, "d")
        with self.assertRaises(ValueError):
            self.counts(ReadResult(first.snapshot, None, last.observations))
        with self.assertRaises(ValueError):
            self.counts(ReadResult(last.snapshot, None, first.observations + last.observations))

    def test_short_traces_against_edge_lists(self):
        # EDGES258 reference: explicitly remove at most one represented pair
        # from each list. A stream break discards the previous endpoint.
        def reference(batches):
            full = latest = hidden = shortcuts = 0
            previous = ()
            for batch in batches:
                if batch is None:
                    previous = ()
                    continue
                path = previous + batch
                edges = [(a, b) for a, b in zip(path, path[1:]) if a != b]
                full += len(edges)
                if previous and previous[0] != batch[-1]:
                    latest += 1
                    pair = (previous[0], batch[-1])
                    if pair in edges:
                        edges.remove(pair)
                    else:
                        shortcuts += 1
                hidden += len(edges)
                previous = batch[-1:]
            return full, latest, hidden, shortcuts

        # Each boundary can stay inside the read, start a new one, or
        # separate two reads with a gap. Three labels suffice for shortcuts.
        for n in range(1, 6):
            for labels in product("pmd", repeat=n):
                for cuts in product(range(3), repeat=n-1):
                    batches, reads, start = [], [], 0
                    for end, mode in enumerate((*cuts, 1), 1):
                        if not mode:
                            continue
                        group = labels[start:end]
                        batches.append(group)
                        reads.append(self.batch(start+1, group))
                        if mode == 2:
                            batches.append(None)
                            reads.append(ReadResult(None, "no_data"))
                        start = end
                    self.assertEqual(self.counts(*reads), reference(batches), batches)


if __name__ == "__main__":
    unittest.main()
