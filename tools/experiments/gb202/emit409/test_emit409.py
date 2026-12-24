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


class Emit409Test(unittest.TestCase):
    def test_one_emit_per_update_with_changing_stats_owner(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359)
        first = {7: output(stats(details(1))), 9: output(None)}
        second = {9: output(stats(details(2))), 7: output(None)}

        self.assertTrue(emitter.emit(first))
        self.assertTrue(emitter.emit(second))

        self.assertEqual(len(sink.records), 2)
        self.assertEqual(sink.records[0]["iteration_index"], 1)
        self.assertEqual(sink.records[1]["iteration_index"], 2)
        self.assertEqual(sink.records[0]["generation"], 359)
        self.assertEqual(sink.records[0]["iteration_boottime_ns"], 123456)
        self.assertNotEqual(sink.records[0]["iteration_boottime_ns"], 999999)
        self.assertEqual(sink.records[0]["phase"], "decode")

    def test_empty_output_still_publishes_actual_details(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359)
        outputs = {0: output(stats(details(4, ctx=1, gen=0)))}

        self.assertTrue(emitter.emit(outputs))

        self.assertEqual(len(sink.records), 1)
        self.assertEqual(sink.records[0]["phase"], "prefill")
        self.assertEqual(sink.records[0]["iteration_index"], 4)
        self.assertEqual(sink.records[0]["iteration_boottime_ns"], 123456)

    def test_missing_data_is_not_reconstructed_or_reassigned(self):
        sink = Recorder()
        emitter = EnginePhaseEmitter409(sink, generation=359)
        self.assertFalse(emitter.emit({}))
        self.assertFalse(emitter.emit({0: output(stats(None))}))
        self.assertFalse(emitter.emit({0: output(None), 1: output(stats(details(1)))}))
        self.assertEqual(sink.records, [])

        self.assertTrue(emitter.emit({0: output(stats(details(2, stamp=None)))}))
        self.assertIsNone(sink.records[0]["iteration_boottime_ns"])

    def test_disabled_emitter_does_not_touch_sink_or_outputs(self):
        sink = FailSink()
        emitter = EnginePhaseEmitter409(sink, generation=359, enabled=False)
        outputs = {0: output(stats(details(1)))}
        original = outputs[0].scheduler_stats

        self.assertFalse(emitter.emit(outputs))
        self.assertEqual(sink.calls, 0)
        self.assertIs(outputs[0].scheduler_stats, original)

    def test_receiver_failure_is_final_and_does_not_change_stock_outputs(self):
        sink = FailSink()
        emitter = EnginePhaseEmitter409(sink, generation=359)
        outputs = {0: output(stats(details(1))), 1: output(None)}
        original = list(outputs)

        self.assertFalse(emitter.emit(outputs))
        self.assertTrue(emitter.failed)
        self.assertEqual(list(outputs), original)
        self.assertFalse(emitter.emit(outputs))
        self.assertEqual(sink.calls, 1)

    def test_real_nonblocking_datagram_contains_only_aggregates(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        sink = DatagramSink409(left)
        emitter = EnginePhaseEmitter409(sink, generation=359)

        self.assertFalse(left.getblocking())
        self.assertTrue(emitter.emit({0: output(stats(details(1, ctx=1, gen=1)))}))
        record = json.loads(right.recv(4096))

        self.assertEqual(record["phase"], "mixed")
        self.assertEqual(record["kv_ppm"], 250000)
        self.assertEqual(record["iteration_boottime_ns"], 123456)
        self.assertNotIn("request_id", record)
        self.assertNotIn("client_index", record)
        self.assertNotIn("text", record)

    def test_closed_receiver_does_not_raise_or_retry(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        sink = DatagramSink409(left)
        emitter = EnginePhaseEmitter409(sink, generation=359)
        right.close()
        outputs = {0: output(stats(details(1)))}

        self.assertFalse(emitter.emit(outputs))
        self.assertFalse(emitter.emit(outputs))


if __name__ == "__main__":
    unittest.main()
