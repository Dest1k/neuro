# SPDX-License-Identifier: MIT
"""CPU replay of the pinned AsyncLLM output-handler call boundaries."""
import os
from pathlib import Path
import secrets
import sys
import time
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotAdapter, SnapshotReader, _decode, _encode

GENERATION = 0x250


def scheduler(index=0, *, dummy=False, details=True, running=0, waiting=0,
              context_requests=0, generation_requests=0):
    iteration_details = None
    if details:
        iteration_details = SimpleNamespace(
            iteration_index=index,
            num_ctx_requests=context_requests,
            num_ctx_tokens=128 if context_requests else 0,
            num_generation_requests=generation_requests,
            num_generation_tokens=6 * generation_requests,
            elapsed_ms=1.0,
            is_dummy=dummy,
        )
    return SimpleNamespace(
        num_running_reqs=running,
        num_waiting_reqs=waiting,
        num_skipped_waiting_reqs=0,
        kv_cache_usage=.25,
        iteration_details=iteration_details,
    )


def iteration():
    return SimpleNamespace(iteration_timestamp=time.time())


class Phase250Replay(unittest.TestCase):
    def setUp(self):
        self.channel = f"phase250-{os.getpid()}-{secrets.token_hex(6)}"
        self.reader = SnapshotReader(self.channel, GENERATION)
        self.addCleanup(self.reader.close)
        self.writer = SnapshotAdapter(self.channel, GENERATION)
        self.addCleanup(self.writer.close)

    def assert_valid(self, kind):
        result = self.reader.read()
        self.assertTrue(result.valid, result.error)
        self.assertEqual(result.snapshot.kind, kind)
        return result.snapshot

    def test_startup_idle_dummy_decode_and_mixed_sequence(self):
        # AsyncLLM: IterationStats() only when log_stats and num_outputs > 0.
        # logger_manager.record still runs with scheduler_stats=None and
        # iteration_stats=None. This must be a status, not a fatal schema error.
        self.assertTrue(self.writer.record(None, None))
        status = self.assert_valid("empty:no_stats")
        self.assertEqual(status.sequence, 1)
        self.assertEqual(dict(status.stats), {})

        # DP dummy details are real but IterationStats is absent. They cannot
        # prove idle or a frontend wall timestamp.
        self.assertTrue(self.writer.record(scheduler(0, dummy=True), None))
        status = self.assert_valid("details:no_timestamp")
        self.assertTrue(status.stats["is_dummy"])
        self.assertEqual(status.sequence, 2)
        self.assertNotIn("iteration_wall_ns", status.stats)

        # A zero-token step or disabled details flag produces no details.
        self.assertTrue(self.writer.record(scheduler(1, details=False), None))
        status = self.assert_valid("empty:no_details")
        self.assertEqual(status.sequence, 3)
        self.assertEqual(status.stats["running"], 0)

        # A real decode output has both scheduler/details and IterationStats.
        self.assertTrue(self.writer.record(
            scheduler(1, running=1, generation_requests=1), iteration()))
        status = self.assert_valid("snapshot")
        self.assertEqual(status.sequence, 4)
        self.assertEqual(status.stats["generation_requests"], 1)
        self.assertEqual(status.stats["iteration_index"], 1)
        self.assertIn("frontend_lag_ns", status.stats)

        # Mixed prefill+decode remains explicit; it is not a pure-decode claim.
        self.assertTrue(self.writer.record(
            scheduler(2, running=2, context_requests=1, generation_requests=1),
            iteration()))
        status = self.assert_valid("snapshot")
        self.assertEqual(status.stats["ctx_requests"], 1)
        self.assertEqual(status.stats["generation_requests"], 1)

        # Missing details with a live IterationStats still preserves queue and
        # timestamp information, without failing the observer.
        self.assertTrue(self.writer.record(
            scheduler(3, details=False, running=1), iteration()))
        status = self.assert_valid("empty:no_details")
        self.assertEqual(status.stats["running"], 1)
        self.assertIn("iteration_wall_ns", status.stats)

        # A genuine rollback is still unsupported rather than a valid phase.
        self.assertFalse(self.writer.record(scheduler(2, running=1), iteration()))
        self.assertEqual(self.reader.read().error, "unsupported")

    def test_empty_status_cannot_smuggle_scheduler_counts(self):
        self.assertTrue(self.writer.record(None, iteration()))
        status = self.assert_valid("empty:no_stats")
        self.assertEqual(dict(status.stats), {})
        with self.assertRaises(TypeError):
            status.stats["running"] = 0
        self.assertEqual(dict(self.reader.read().snapshot.stats), {})
        with self.assertRaises(ValueError):
            _decode(_encode(dict(version=1, kind="empty:no_stats",
                                 generation=GENERATION, sequence=1, engine_index=0,
                                 source_time_ns=1, stats={"running": 0})))


if __name__ == "__main__":
    unittest.main()
