# SPDX-License-Identifier: MIT
"""CPU tests. Set NEURO_BRIDGE244_DIR for the actual STARTUP263 transport."""
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reader359

BRIDGE = os.environ.get("NEURO_BRIDGE244_DIR")


def packet(index=0, kind="snapshot", **extra):
    stats = dict(iteration_index=index, is_dummy=0, ctx_requests=0, ctx_tokens=0,
                 generation_requests=1, generation_tokens=6, frontend_lag_ns=3)
    stats.update(extra)
    return SimpleNamespace(source_time_ns=100 + index, kind=kind, stats=stats)


class Sequence:
    ttl_ns = 350_000_000

    def __init__(self, events):
        self.events = iter(events)
        self.now = 0

    def wait_readable(self, timeout):
        self.now += 1
        self.event = next(self.events, None)
        if self.event is None:
            self.now += int(timeout * 1e9)
            return False
        return True

    def read(self):
        if isinstance(self.event, str):
            return SimpleNamespace(error=self.event, observations=())
        return SimpleNamespace(error=None, observations=self.event)


def simulate(events):
    reader = Sequence(events)
    with patch.object(reader359, "_boottime_ns", lambda: reader.now), \
            patch.object(time, "monotonic_ns", return_value=10_000):
        return reader359._observe(reader, 100, 2_000_000_000)


class ReaderTests(unittest.TestCase):
    def test_long_capture_retains_aggregates_and_bounded_runs(self):
        events = [[packet(i, is_dummy=i % 2)] for i in range(1100)]
        result = simulate(events)
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["outcome"], "deadline")
        self.assertEqual(result["batches"], 1100)
        self.assertEqual(result["phases"], {"decode": 550, "dummy": 550})
        self.assertEqual(len(result["callback_runs"]), 256)
        self.assertEqual(result["omitted_runs"], 844)
        self.assertEqual(result["callback_runs"][-1]["last_ns"], 1099)

    def test_all_observations_and_gaps(self):
        result = simulate([[packet(1), packet(2), packet(4), packet(5, ctx_tokens=1)],
                           [packet(6, "details:no_timestamp"), packet(7, generation_tokens=0)]])
        self.assertEqual(result["packets"], 6)
        self.assertEqual(result["max_batch"], 4)
        self.assertEqual(result["iteration_gaps"], 1)
        self.assertEqual(result["phases"],
                         {"decode": 3, "mixed": 1, "details:no_timestamp": 1, "unknown": 1})
        self.assertEqual(result["callback_runs"][0],
                         dict(phase="decode", first_ns=1, last_ns=2, count=2))

    def test_silence_is_no_evidence(self):
        result = simulate([])
        self.assertEqual(result["packets"], 0)
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["callback_runs"], [])
        self.assertIsNone(result["max_delivery_ns"])

    def test_terminal_failure_is_not_reopened(self):
        for error in ("integrity", "backlog", "stop", "unsupported", "transport"):
            result = simulate([[packet()], error, [packet(1)]])
            self.assertEqual(result["outcome"], error)
            self.assertEqual(result["packets"], 1)
            self.assertEqual(result["state"], "HOLD")

    def test_reject_stale_or_reversed_timing(self):
        result = simulate([[packet(0, frontend_lag_ns=350_000_000)]])
        self.assertEqual(result["outcome"], "stale")
        self.assertEqual(result["packets"], 0)
        result = simulate([[packet(1), packet(0)]])
        self.assertEqual(result["outcome"], "integrity")

    def test_invalid_budget(self):
        for value in (True, None, 0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                reader359.collect(max_seconds=value)

    @unittest.skipUnless(BRIDGE, "set NEURO_BRIDGE244_DIR to the STARTUP263 source")
    def test_real_transport_survives_silence_without_reconnect(self):
        with patch.object(sys, "path", [BRIDGE, *sys.path]):
            from startup263 import LazyShadowLogger
        channel = "shadow-" + secrets.token_hex(8)
        writer = LazyShadowLogger(channel, 359)
        self.addCleanup(writer.close)

        def publish(index):
            details = SimpleNamespace(iteration_index=index, num_ctx_requests=0,
                                      num_ctx_tokens=0, num_generation_requests=1,
                                      num_generation_tokens=6, elapsed_ms=1.5, is_dummy=False)
            scheduler = SimpleNamespace(num_running_reqs=1, num_waiting_reqs=0,
                                        num_skipped_waiting_reqs=0, kv_cache_usage=.25,
                                        iteration_details=details)
            writer.record(scheduler, SimpleNamespace(iteration_timestamp=time.time()))

        later = threading.Timer(.42, publish, args=(1,))
        self.addCleanup(later.cancel)

        def ready():
            publish(0)
            later.start()

        with patch.dict(os.environ, NEURO_BRIDGE244_CHANNEL=channel,
                        NEURO_BRIDGE244_GENERATION="359"):
            result = reader359.collect(max_seconds=.95, ready=ready)
        later.join()
        self.assertEqual(writer.attempts, 1)
        self.assertEqual(writer.published, 2)
        self.assertEqual(result["phases"], {"decode": 2})
        self.assertEqual(result["expiries"], 2)
        self.assertEqual(len(result["callback_runs"]), 2)
        self.assertTrue(result["tail_expired"])
        self.assertEqual(result["state"], "HOLD")
        self.assertNotIn(channel, json.dumps(result))
        self.assertNotIn("iteration_wall_ns", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
