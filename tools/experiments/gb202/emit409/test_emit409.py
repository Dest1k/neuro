# SPDX-License-Identifier: MIT
import json
import socket
from types import SimpleNamespace
import unittest

from emit409 import DatagramSink409, EnginePhaseEmitter409


def details(index, *, ctx=0, gen=1, stamp=123456, dummy=False):
    return SimpleNamespace(
        iteration_index=index,
        num_ctx_requests=ctx,
        num_ctx_tokens=ctx * 10,
        num_generation_requests=gen,
        num_generation_tokens=gen * 4,
        is_dummy=dummy,
        iteration_boottime_ns=stamp,
    )


def stats(detail):
    return SimpleNamespace(
        num_running_reqs=1,
        num_waiting_reqs=0,
        kv_cache_usage=0.25,
        num_skipped_waiting_reqs=2,
        iteration_details=detail,
    )


def output(stat, *, engine_index=0):
    return SimpleNamespace(
        engine_index=engine_index,
        scheduler_stats=stat,
        iteration_boottime_ns=999999,
    )


class Recorder:
    def __init__(self):
        self.records = []

    def __call__(self, record):
        self.records.append(record)
        return True


class FailSink:
    def __init__(self):
        self.calls = 0

    def __call__(self, _record):
        self.calls += 1
        raise BlockingIOError


class ShortSocket:
    def __init__(self):
        self.type = socket.SOCK_DGRAM
        self.calls = 0

    def setblocking(self, _value):
        return None

    def send(self, payload):
        self.calls += 1
        return len(payload) - 1


class Emit409Test(unittest.TestCase):
    def test_one_emit_per_update_with_changing_stats_owner(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=3)
        first = {7: output(stats(details(1))), 9: output(None)}
        second = {9: output(stats(details(2))), 7: output(None)}

        self.assertTrue(emitter.emit(first))
        self.assertTrue(emitter.emit(second))

        self.assertEqual(len(sink.records), 2)
        self.assertEqual(sink.records[0]["iteration_index"], 1)
        self.assertEqual(sink.records[1]["iteration_index"], 2)
        self.assertEqual(sink.records[0]["generation"], 359)
        self.assertEqual(sink.records[0]["engine_index"], 3)
        self.assertEqual(sink.records[0]["skipped_waiting"], 2)
        self.assertEqual(first[7].engine_index, 0)
        self.assertEqual(sink.records[0]["iteration_boottime_ns"], 123456)
        self.assertNotEqual(sink.records[0]["iteration_boottime_ns"], 999999)
        self.assertEqual(sink.records[0]["phase"], "decode")

    def test_empty_output_still_publishes_actual_details(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0)
        outputs = {0: output(stats(details(4, ctx=1, gen=0)))}

        self.assertTrue(emitter.emit(outputs))

        self.assertEqual(len(sink.records), 1)
        self.assertEqual(sink.records[0]["phase"], "prefill")
        self.assertEqual(sink.records[0]["iteration_index"], 4)
        self.assertEqual(sink.records[0]["iteration_boottime_ns"], 123456)

    def test_missing_data_is_not_reconstructed_or_reassigned(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0)
        self.assertFalse(emitter.emit({}))
        self.assertFalse(emitter.emit({0: output(stats(None))}))
        self.assertFalse(emitter.emit({0: output(None), 1: output(stats(details(1)))}))
        self.assertEqual(sink.records, [])

        self.assertTrue(emitter.emit({0: output(stats(details(2, stamp=None)))}))
        self.assertIsNone(sink.records[0]["iteration_boottime_ns"])

        without_skipped = stats(details(3))
        del without_skipped.num_skipped_waiting_reqs
        self.assertTrue(emitter.emit({0: output(without_skipped)}))
        self.assertIsNone(sink.records[1]["skipped_waiting"])

    def test_disabled_emitter_does_not_touch_sink_or_outputs(self):
        sink = FailSink()
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0, enabled=False)
        outputs = {0: output(stats(details(1)))}
        original = outputs[0].scheduler_stats

        self.assertFalse(emitter.emit(outputs))
        self.assertEqual(sink.calls, 0)
        self.assertIs(outputs[0].scheduler_stats, original)

    def test_receiver_failure_is_final_and_does_not_change_stock_outputs(self):
        sink = FailSink()
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0)
        outputs = {0: output(stats(details(1))), 1: output(None)}
        original = list(outputs)

        self.assertFalse(emitter.emit(outputs))
        self.assertTrue(emitter.failed)
        self.assertEqual(list(outputs), original)
        self.assertFalse(emitter.emit(outputs))
        self.assertEqual(sink.calls, 1)

    def test_real_nonblocking_datagram_contains_only_aggregates(self):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        sink = DatagramSink409(left)
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0)

        self.assertFalse(left.getblocking())
        self.assertTrue(emitter.emit({0: output(stats(details(1, ctx=1, gen=1)))}))
        record = json.loads(right.recv(4096))

        self.assertEqual(record["phase"], "mixed")
        self.assertEqual(record["kv_ppm"], 250000)
        self.assertEqual(record["skipped_waiting"], 2)
        self.assertEqual(record["iteration_boottime_ns"], 123456)
        self.assertNotIn("request_id", record)
        self.assertNotIn("client_index", record)
        self.assertNotIn("text", record)

    def test_stream_socket_is_rejected(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        with self.assertRaises(ValueError):
            DatagramSink409(left)

    def test_short_send_is_terminal_and_not_retried(self):
        sink_socket = ShortSocket()
        emitter = EnginePhaseEmitter409(
            DatagramSink409(sink_socket), generation=359, engine_index=0)
        outputs = {0: output(stats(details(1)))}

        self.assertFalse(emitter.emit(outputs))
        self.assertTrue(emitter.failed)
        self.assertFalse(emitter.emit(outputs))
        self.assertEqual(sink_socket.calls, 1)

    def test_buffer_overflow_is_not_retried_after_drain(self):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        emitter = EnginePhaseEmitter409(
            DatagramSink409(left), generation=359, engine_index=0)
        outputs = {0: output(stats(details(1)))}
        original = outputs[0].scheduler_stats

        for _ in range(20000):
            if not emitter.emit(outputs):
                break
        self.assertTrue(emitter.failed)
        self.assertIs(outputs[0].scheduler_stats, original)

        right.setblocking(False)
        drained = 0
        with self.assertRaises(BlockingIOError):
            while True:
                right.recv(4096)
                drained += 1
        self.assertGreater(drained, 0)
        self.assertFalse(emitter.emit(outputs))
        with self.assertRaises(BlockingIOError):
            right.recv(4096)

    def test_closed_receiver_does_not_raise_or_retry(self):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(left.close)
        sink = DatagramSink409(left)
        emitter = EnginePhaseEmitter409(sink, generation=359, engine_index=0)
        right.close()
        outputs = {0: output(stats(details(1)))}

        self.assertFalse(emitter.emit(outputs))
        self.assertFalse(emitter.emit(outputs))


if __name__ == "__main__":
    unittest.main()
