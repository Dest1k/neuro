# SPDX-License-Identifier: MIT
"""Separate-process bounded collection. No inference, model calls or user data."""
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import Snapshot, SnapshotAdapter
from collect257 import _expiry_seconds, collect
from test_phase250 import iteration, scheduler

GENERATION = 0x257


def collect_entry(channel, generation, config, connection):
    report = collect(channel, generation, ready=lambda: connection.send("ready"), **config)
    connection.send(json.loads(json.dumps(report)))
    connection.close()


def writer_entry(channel, generation, mode):
    writer = SnapshotAdapter(channel, generation)
    writer.record(scheduler(0, running=1, generation_requests=1), iteration())
    if mode == "stop":
        writer.close()
    elif mode == "crash":
        writer.crash()
    elif mode == "many":
        writer.record(scheduler(1, running=1, generation_requests=1), iteration())
        writer.record(scheduler(2, running=1, generation_requests=1), iteration())
        time.sleep(.5)
        writer.crash()
    elif mode == "alive":
        time.sleep(1)
        writer.crash()


class Collect257Tests(unittest.TestCase):
    def setUp(self):
        self.channel = f"collect257-{os.getpid()}-{secrets.token_hex(6)}"

    def start_collector(self, **config):
        parent, child = multiprocessing.Pipe(False)
        process = multiprocessing.get_context("spawn").Process(
            target=collect_entry,
            args=(self.channel, GENERATION, config, child))
        process.start()
        self.assertEqual(parent.recv(), "ready")
        self.addCleanup(parent.close)
        self.addCleanup(lambda: process.is_alive() and process.terminate())
        return process, parent

    def start_writer(self, mode="stop", generation=GENERATION):
        process = multiprocessing.get_context("spawn").Process(
            target=writer_entry, args=(self.channel, generation, mode))
        process.start()
        self.addCleanup(lambda: process.is_alive() and process.terminate())
        return process

    def test_stop_delivers_bounded_json_report(self):
        collector, parent = self.start_collector(max_seconds=1)
        writer = self.start_writer()
        writer.join(5)
        self.assertEqual(writer.exitcode, 0)
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "stop")
        self.assertTrue(report["complete"])
        self.assertIn(report["result_count"], (1, 2))
        self.assertEqual(report["shadow"]["total_statuses"], report["result_count"] - 1)
        self.assertEqual(report["shadow"]["errors"], {"stop": 1})

    def test_long_silence_is_deadline_not_idle(self):
        collector, parent = self.start_collector(max_seconds=.03)
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "deadline")
        self.assertFalse(report["complete"])
        self.assertEqual(report["shadow"]["total_statuses"], 0)
        self.assertEqual(report["shadow"]["no_data_reads"], 1)
        self.assertNotIn("idle", report)

    def test_crash_becomes_stale_not_accepted_work(self):
        collector, parent = self.start_collector(max_seconds=.3, ttl_ns=20_000_000)
        writer = self.start_writer("crash")
        writer.join(5)
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "stale")
        self.assertFalse(report["complete"])
        self.assertEqual(report["shadow"]["total_statuses"], 1)
        self.assertEqual(report["shadow"]["errors"], {"stale": 1})

    def test_generation_mismatch_is_not_a_new_valid_epoch(self):
        collector, parent = self.start_collector(max_seconds=1)
        writer = self.start_writer(generation=GENERATION + 1)
        writer.join(5)
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "integrity")
        self.assertFalse(report["complete"])
        self.assertEqual(report["shadow"]["errors"], {"integrity": 1})

    def test_deadline_with_valid_snapshot_is_not_none(self):
        collector, parent = self.start_collector(max_seconds=.2, ttl_ns=2_000_000_000)
        self.start_writer("alive")
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "deadline")
        self.assertFalse(report["complete"])
        self.assertEqual(report["shadow"]["total_statuses"], 1)

    def test_expiry_uses_earliest_source_and_frontend(self):
        latest = Snapshot(GENERATION, 1, 0, 100, {"iteration_wall_ns": 50})
        self.assertAlmostEqual(_expiry_seconds(latest, 20, 100, 60), 1e-8)
        no_wall = Snapshot(GENERATION, 1, 0, 100, {})
        self.assertAlmostEqual(_expiry_seconds(no_wall, 20, 100, 60), 2e-8)
        self.assertEqual(_expiry_seconds(latest, 20, 10_000, 10_000), 0)

    def test_result_bound_is_enforced(self):
        collector, parent = self.start_collector(max_seconds=1, max_results=1)
        self.start_writer("many")
        report = parent.recv()
        collector.join(5)
        self.assertEqual(collector.exitcode, 0)
        self.assertEqual(report["outcome"], "bounded")
        self.assertFalse(report["complete"])
        self.assertEqual(report["result_count"], 1)
        self.assertLessEqual(report["shadow"]["total_statuses"], 3)


if __name__ == "__main__":
    unittest.main()
