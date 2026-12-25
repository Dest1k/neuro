# SPDX-License-Identifier: MIT
from dataclasses import replace
import os
from pathlib import Path
import socket
import sys
import unittest

SOURCE = os.environ.get("NEURO_PULSE508_SOURCE")
sys.path.insert(0, str(Path(__file__).resolve().parent))
if SOURCE:
    sys.path.insert(0, str(Path(SOURCE).resolve()))
    from bridge244 import ReadResult, Snapshot as BridgeSnapshot
    from enginefeed503 import EngineFeed
    from probe359 import Gateway, Plan, Safety, Stream
    from publish359 import Publisher, Warm
    from tap359 import Capture, Emitter
    from pulse508 import TapPulse

MS = 1_000_000
NOW, STOP = 1000 * MS, 1005 * MS
GEN = tuple(str(i) * 32 for i in range(4))
LINES = tuple(f"NPREP1 2 {NOW - MS} {gen}\n".encode() for gen in GEN)


def hold(gen):
    stamp = 980 * MS
    return Warm(2, stamp, stamp + 348 * MS, 0, False,
                f"NDRAIN2 2 {stamp+1} 0 0 0 {stamp+2} 0 {gen}\n".encode())


WARM = tuple((hold(gen),) for gen in GEN) if SOURCE else ()


def packet(index=0, *, kind="snapshot", generation=7, source=1000 * MS,
           prefill=False, sequence=None):
    stats = dict(
        running=1, waiting=0, skipped_waiting=0, kv_ppm=820_000,
        iteration_index=index, ctx_requests=int(prefill), ctx_tokens=4 if prefill else 0,
        generation_requests=0 if prefill else 1,
        generation_tokens=0 if prefill else 8, elapsed_ns=1000,
        is_dummy=0, iteration_wall_ns=900 * MS, frontend_lag_ns=MS,
    )
    if kind == "details:no_timestamp":
        stats.pop("iteration_wall_ns")
        stats.pop("frontend_lag_ns")
    elif kind == "empty:no_details":
        stats = {name: stats[name] for name in
                 ("running", "waiting", "skipped_waiting", "kv_ppm")}
    snapshot = BridgeSnapshot(
        generation, index + 1 if sequence is None else sequence, 0, source, stats, kind)
    return ReadResult(snapshot, None, (snapshot,))


class Writer:
    def __init__(self):
        self.active = True
        self.sequence = 2
        self.calls = []
        self.on_send = None

    def send(self, decision, *, retries):
        assert retries == 0
        self.calls.append((decision.permille, decision.release))
        if self.on_send:
            self.on_send(decision)
        self.sequence += 1
        return self.sequence


class Harness:
    def __init__(self):
        self.plan = Plan("trial", 1, "r43-run", ("a",), 4, MS, 1500 * MS,
                         5 * MS, ttft_ns=980 * MS, gap_ns=60 * MS,
                         response_ns=1200 * MS)
        self.writers = tuple(Writer() for _ in range(4))
        self.closed = 0
        self.publisher = Publisher(
            self.plan, self.writers, GEN, clock=lambda: NOW,
            armed=lambda operation, stop: operation == "trial" and stop == STOP,
            close_all=lambda: setattr(self, "closed", self.closed + 1))
        reader = type("Reader", (), dict(generation=7, engine_index=0,
                                         ttl_ns=100 * MS))()
        self.feed = EngineFeed.from_reader(reader, engine_generation="r43-run")
        self.gateway = Gateway(999 * MS, 1013 * MS, 1, self.plan.rids, True, True)
        self.safety = Safety(NOW, 1022 * MS, "trial", True, True, STOP)
        self.stream = Stream(997 * MS, 1012 * MS, "a", 10 * MS, 20 * MS,
                             1, 1, 0, 1020 * MS, True)
        self.result = None
        self.pressure = True
        self.bracket = (951 * MS, 1001 * MS, 951 * MS + 2000)
        self.errors = []
        self.samples = []
        self.tap = TapPulse(self.publisher, self.feed, self.observe, self.plan,
                            on_error=self.errors.append, max_clock_error_ns=MS)
        original_publish = self.publisher.publish

        def checked_publish(sample, prepared, warm):
            self.samples.append(sample)
            return original_publish(sample, prepared, warm)

        self.publisher.publish = checked_publish
        writer, self.reader = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        writer.settimeout(1.0)
        self.writer = writer
        self.emitter = Emitter(writer)
        self.capture = Capture(self.tap.sink, self.publisher.revoke)

    def observe(self):
        return (self.result, 1001 * MS, self.pressure, LINES, WARM,
                self.gateway, self.safety, self.stream, self.bracket)

    def send(self, kind, stamp, count=None):
        self.emitter(kind, stamp, count)
        self.capture.feed(self.reader.recv(100), 1000 * MS)

    def close(self):
        self.writer.close()
        self.reader.close()


@unittest.skipUnless(SOURCE, "set NEURO_PULSE508_SOURCE to the reviewed copies")
class Pulse508Test(unittest.TestCase):
    def harness(self):
        harness = Harness()
        self.addCleanup(harness.close)
        return harness

    def test_tp4_only_decode_publishes_once_and_finishes(self):
        h = self.harness()
        h.result = packet(0, prefill=True)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertTrue(all(not writer.calls for writer in h.writers))
        h.bracket = (951 * MS + 1000, 1001 * MS + 1000, 951 * MS + 3000)
        h.stream = replace(h.stream, at_ns=998 * MS, progress_by_ns=1021 * MS)
        h.result = packet(1, kind="details:no_timestamp")
        h.send(b"T", 940 * MS, 2)
        self.assertTrue(all(not writer.calls for writer in h.writers))
        h.bracket = (951 * MS + 2000, 1001 * MS + 2000, 951 * MS + 4000)
        h.stream = replace(h.stream, at_ns=999 * MS, progress_by_ns=1022 * MS)
        h.result = packet(2, sequence=3)
        h.send(b"T", 945 * MS, 3)
        self.assertEqual([writer.calls for writer in h.writers], [[(1, False)]] * 4)
        self.assertEqual(len(h.samples), 1)
        stream = h.samples[0].streams[0]
        self.assertEqual(stream.worst_gap_ns, 40 * MS)
        self.assertEqual(stream.at_ns, 999 * MS)
        self.assertEqual(stream.progress_by_ns, 1022 * MS)
        h.stream = replace(h.stream, at_ns=1000 * MS, progress_by_ns=1023 * MS)
        h.result = packet(3, sequence=4)
        h.send(b"T", 946 * MS, 4)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")
        self.assertEqual([writer.calls for writer in h.writers],
                         [[(1, False), (0, True)]] * 4)
        self.assertEqual(len(h.samples), 1)
        self.assertEqual(h.closed, 0)

    def test_stale_snapshot_revokes_without_interrupting_finish(self):
        h = self.harness()
        h.result = packet(0, source=900 * MS)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)

    def test_generation_change_revokes(self):
        h = self.harness()
        h.result = packet(0, generation=8)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")

    def test_clock_domain_change_revokes(self):
        h = self.harness()
        h.result = packet(0, prefill=True)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertTrue(all(not writer.calls for writer in h.writers))
        h.bracket = (1051 * MS, 1151 * MS, 1051 * MS + 2000)
        h.result = packet(1)
        h.send(b"T", 940 * MS, 2)
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)

    def test_excess_clock_error_revokes(self):
        h = self.harness()
        h.bracket = (900 * MS, 999 * MS, 1006 * MS)
        h.result = packet(0)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)

    def test_late_first_text_revokes(self):
        h = self.harness()
        h.result = packet(0)
        h.send(b"S", 10 * MS)
        h.send(b"T", 999 * MS, 1)
        self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)

    def test_incomplete_and_pressure_loss_after_publish_revokes(self):
        h = self.harness()
        h.result = packet(0, kind="details:no_timestamp")
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        self.assertTrue(all(not writer.calls for writer in h.writers))
        h.result = packet(1, kind="details:no_timestamp")
        h.send(b"T", 940 * MS, 2)
        h.result = packet(2, sequence=3)
        h.send(b"T", 941 * MS, 3)
        self.assertEqual([writer.calls for writer in h.writers], [[(1, False)]] * 4)
        h.pressure = False
        h.result = packet(3, kind="empty:no_details")
        h.send(b"T", 942 * MS, 4)
        self.assertEqual([writer.calls for writer in h.writers],
                         [[(1, False), (0, True)]] * 4)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")

    def test_stale_stream_or_progress_revokes(self):
        for at_ns, progress in ((980 * MS, 1020 * MS), (990 * MS, 989 * MS)):
            with self.subTest(at_ns=at_ns, progress=progress):
                h = self.harness()
                h.result = packet(0, prefill=True)
                h.send(b"S", 10 * MS)
                h.send(b"T", 900 * MS, 1)
                h.result = packet(1, kind="details:no_timestamp")
                h.send(b"T", 940 * MS, 2)
                h.stream = replace(h.stream, at_ns=at_ns, progress_by_ns=progress)
                h.result = packet(2, sequence=3)
                h.send(b"T", 941 * MS, 3)
                self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)

    def test_publish_exception_is_reported_and_f_finishes(self):
        h = self.harness()

        def fail(decision):
            if decision.permille:
                raise OSError("synthetic publish failure")

        h.writers[1].on_send = fail
        h.result = packet(0, prefill=True)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        h.result = packet(1, kind="details:no_timestamp")
        h.send(b"T", 940 * MS, 2)
        h.result = packet(2, sequence=3)
        h.send(b"T", 941 * MS, 3)
        self.assertIn("publish", h.errors)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")

    def test_revoke_exception_is_reported_and_f_finishes(self):
        h = self.harness()

        def fail(decision):
            if not decision.permille:
                raise OSError("synthetic revoke failure")

        for writer in h.writers:
            writer.on_send = fail
        h.result = packet(0, prefill=True)
        h.send(b"S", 10 * MS)
        h.send(b"T", 900 * MS, 1)
        h.result = packet(1, kind="details:no_timestamp")
        h.send(b"T", 940 * MS, 2)
        h.result = packet(2, sequence=3)
        h.send(b"T", 941 * MS, 3)
        h.result = packet(3, kind="empty:no_details")
        h.send(b"T", 942 * MS, 4)
        self.assertIn("revoke", h.errors)
        h.send(b"Z", 950 * MS)
        self.assertEqual(h.capture.reason, "finished")

    def test_pressure_failure_revokes(self):
        for pressure in (False, None, 1):
            with self.subTest(pressure=pressure):
                h = self.harness()
                h.pressure = pressure
                h.result = packet(0)
                h.send(b"S", 10 * MS)
                h.send(b"T", 900 * MS, 1)
                self.assertEqual([writer.calls for writer in h.writers], [[(0, True)]] * 4)


if __name__ == "__main__":
    unittest.main()
