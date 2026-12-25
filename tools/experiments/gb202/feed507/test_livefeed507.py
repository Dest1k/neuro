# SPDX-License-Identifier: MIT
"""Offline EngineFeed checks with real local bridge244 datagrams."""
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import unittest

SOURCE = os.environ.get("NEURO_FEED507_SOURCE")
if SOURCE:
    sys.path.insert(0, str(Path(SOURCE).resolve()))
    from bridge244 import SnapshotAdapter, SnapshotReader
    from enginefeed503 import EngineFeed
    from probe359 import Engine, Gateway, Plan, Probe, Safety, Snapshot, Stream


@unittest.skipUnless(SOURCE, "set NEURO_FEED507_SOURCE to the reviewed copies")
class LiveFeed507Test(unittest.TestCase):
    def setUp(self):
        self.channel = f"livefeed507-{os.getpid()}"
        self.generation = 507

    def wire(self, ttl_ns=350_000_000):
        reader = SnapshotReader(self.channel, self.generation, ttl_ns=ttl_ns)
        writer = SnapshotAdapter(self.channel, self.generation, ttl_ns=ttl_ns)
        self.addCleanup(writer.crash)
        self.addCleanup(reader.close)
        return reader, writer, EngineFeed.from_reader(reader)

    @staticmethod
    def details(index, phase):
        prefill = phase == "prefill"
        decode = phase == "decode"
        return SimpleNamespace(
            iteration_index=index,
            num_ctx_requests=int(prefill),
            num_ctx_tokens=4 if prefill else 0,
            num_generation_requests=int(decode),
            num_generation_tokens=1 if decode else 0,
            elapsed_ms=0.25,
            is_dummy=False,
        )

    @staticmethod
    def scheduler(details):
        return SimpleNamespace(
            num_running_reqs=1,
            num_waiting_reqs=0,
            num_skipped_waiting_reqs=0,
            kv_cache_usage=0.125,
            iteration_details=details,
        )

    @staticmethod
    def iteration():
        return SimpleNamespace(iteration_timestamp=time.time())

    def read(self, reader, feed, *, pressure_clear=True):
        self.assertTrue(reader.wait_readable(1.0))
        result = reader.read()
        received_ns = time.monotonic_ns()
        engine = feed.adapt(
            result, received_ns=received_ns, pressure_clear=pressure_clear)
        return result, engine

    def decide(self, engine):
        now = time.monotonic_ns()
        begin = now - 1_000_000_000
        end = now + 1_000_000_000
        stop = now + 50_000_000
        plan = Plan(
            operation="test-operation", revision=1,
            engine_generation=engine.generation, rids=("test-rid",), width=1,
            begin_ns=begin, end_ns=end, max_pulse_ns=100_000_000,
            ttft_ns=1_000_000_000, gap_ns=1_000_000_000,
            response_ns=2_000_000_000,
        )
        gateway = Gateway(
            at_ns=now, expires_ns=now + 500_000_000,
            revision=1, rids=("test-rid",), isolated=True, demand_clear=True,
        )
        safety = Safety(
            at_ns=now, expires_ns=now + 500_000_000,
            operation="test-operation", protections_ok=True, hold_acked=True,
            stop_by_ns=stop,
        )
        first = engine.at_ns - 1000
        stream = Stream(
            at_ns=now, expires_ns=now + 500_000_000,
            rid="test-rid", request_ns=begin, body_sent_ns=begin + 1,
            first_text_ns=first, last_text_ns=first, worst_gap_ns=0,
            progress_by_ns=stop + 1, active=True,
        )
        probe = Probe(plan)
        return probe, probe.decide(now, Snapshot(gateway, engine, safety, (stream,)))

    def test_real_wire_phases_and_probe_revocation(self):
        reader, writer, feed = self.wire()
        writer.record(self.scheduler(self.details(0, "prefill")), self.iteration())
        result, engine = self.read(reader, feed)
        self.assertEqual(result.observations[-1].kind, "snapshot")
        self.assertIsInstance(engine, Engine)
        _, proposal = self.decide(engine)
        self.assertEqual(proposal.reason, "engine")
        self.assertEqual(proposal.duty, (0, 0, 0, 0))

        writer.record(self.scheduler(self.details(1, "decode")), None)
        writer.record(self.scheduler(None), None)
        writer.record(self.scheduler(self.details(2, "decode")), self.iteration())
        result, engine = self.read(reader, feed)
        self.assertEqual(
            [packet.kind for packet in result.observations],
            ["details:no_timestamp", "empty:no_details", "snapshot"],
        )
        self.assertIsInstance(engine, Engine)
        self.assertEqual(engine.ctx_requests, 0)
        self.assertEqual(engine.generation_requests, 1)
        probe, proposal = self.decide(engine)
        self.assertEqual(proposal.duty, (1, 0, 0, 0))
        self.assertEqual(proposal.reason, "decode")
        revoked = probe.revoke()
        self.assertEqual(revoked.duty, (0, 0, 0, 0))
        self.assertEqual(revoked.reason, "revoked")
        self.assertEqual(probe.decide(time.monotonic_ns(), None).reason, "spent")

    def test_incomplete_final_holds_until_fresh_decode(self):
        reader, writer, feed = self.wire()
        writer.record(self.scheduler(self.details(0, "prefill")), self.iteration())
        writer.record(self.scheduler(self.details(1, "decode")), None)
        writer.record(self.scheduler(None), None)
        result, engine = self.read(reader, feed)
        self.assertEqual(result.observations[-1].kind, "empty:no_details")
        self.assertIsNone(engine)
        self.assertEqual(feed.expected_sequence, 4)
        writer.record(self.scheduler(self.details(2, "decode")), self.iteration())
        result, engine = self.read(reader, feed)
        self.assertEqual(result.observations[-1].kind, "snapshot")
        self.assertIsInstance(engine, Engine)
        _, proposal = self.decide(engine)
        self.assertEqual(proposal.duty, (1, 0, 0, 0))

    def test_generation_change_never_releases(self):
        reader, writer, feed = self.wire()
        writer.record(self.scheduler(self.details(0, "decode")), self.iteration())
        result, engine = self.read(reader, feed)
        self.assertIsInstance(engine, Engine)
        other = SnapshotAdapter(self.channel, self.generation + 1)
        self.addCleanup(other.crash)
        other.record(self.scheduler(self.details(0, "decode")), self.iteration())
        result, engine = self.read(reader, feed)
        self.assertIsNotNone(result.error)
        self.assertIsNone(engine)

    def test_stale_snapshot_never_releases(self):
        reader, writer, feed = self.wire(ttl_ns=50_000_000)
        writer.record(self.scheduler(self.details(0, "decode")), self.iteration())
        time.sleep(0.06)
        result, engine = self.read(reader, feed)
        self.assertIsNotNone(result.error)
        self.assertIsNone(engine)

    def test_external_pressure_failure_holds(self):
        reader, writer, feed = self.wire()
        writer.record(self.scheduler(self.details(0, "decode")), self.iteration())
        _, engine = self.read(reader, feed, pressure_clear=False)
        self.assertIsInstance(engine, Engine)
        self.assertIs(engine.pressure_clear, False)
        _, proposal = self.decide(engine)
        self.assertEqual(proposal.reason, "engine")
        self.assertEqual(proposal.duty, (0, 0, 0, 0))


if __name__ == "__main__":
    unittest.main()
