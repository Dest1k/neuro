# SPDX-License-Identifier: MIT
"""Use the STEPYIELD1 harness and a separately pinned reference add method."""
import __future__
import ast
import asyncio
from collections.abc import MutableSequence
import hashlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.collector376 import observed_collector
from tools import replay_r43_stepyield as replay

PROCESSOR = os.environ.get("NEURO_R43_OUTPUT_PROCESSOR")
REFERENCE = os.environ.get("NEURO_UPSTREAM_OUTPUTS")
ADD_SHA = "202786186b380c780aa8056cad8641bd93c922002f443eef59acaf658043945b"


def reference_packet():
    raw = Path(REFERENCE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ADD_SHA:
        raise ValueError("unexpected upstream outputs.py")
    owner, = [n for n in ast.parse(raw).body if isinstance(n, ast.ClassDef)
              and n.name == "RequestOutput"]
    method, = [n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == "add"]
    namespace = {"MutableSequence": MutableSequence}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "upstream-add", "exec",
                 flags=__future__.annotations.compiler_flag), namespace)
    return type("ReferencePacket", (replay.Packet,), {"add": namespace["add"]})


def packet(cls, count, final=False):
    choice = NS(index=0, token_ids=[0] * count, text="", logprobs=None,
                sampling_mask=None, spec_decode_metrics=None, cumulative_logprob=None,
                routed_experts=None, weight_versions=None,
                finish_reason="stop" if final else None, stop_reason=None)
    return cls(outputs=[choice], finished=final, kv_transfer_params=None,
               ec_transfer_params=None)


@unittest.skipUnless(PROCESSOR and REFERENCE, "requires r43 files and upstream outputs.py")
class HandoffTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        replay.sk.load_snapshot(Path(PROCESSOR).parents[2], generation=True)
        cls.packet_type = reference_packet()

    def trial(self, enabled=True, limit=32):
        c = replay.Trial(False, False)
        c.scope["RequestOutput"] = self.packet_type
        if enabled:
            c.scope["RequestOutputCollector"] = observed_collector(
                c.collector, replay.MARKER, max_pending=limit)
        return c

    def collector(self, kind="delta"):
        trial = self.trial()
        return trial.scope["RequestOutputCollector"](kind, "synthetic")

    async def sequence(self, enabled, limit=32):
        c = self.trial(enabled, limit)
        readers = []
        try:
            waiting = await replay.waiting(c, readers)
            self.assertTrue(c.q.aggregate)
            c.submit([1])
            first = await asyncio.wait_for(waiting, 2)
            if enabled:
                self.assertEqual(c.q.last_span[:4], (0, 0, 1, False))
                self.assertFalse(c.q.dequeue_complete())
            # Producer gets two output batches ahead of the next anext.
            c.submit([1, 1])
            c.submit([1, 1, 1], final=True)
            await asyncio.wait_for(c.parked.wait(), 2)
            self.assertTrue(c.q.ready.is_set())
            pending = c.q.output
            if enabled:
                self.assertFalse(c.q.dequeue_complete())
            last = await asyncio.wait_for(anext(c.gen), 2)
            self.assertIs(last, pending)
            with self.assertRaises(StopAsyncIteration):
                await anext(c.gen)
            self.assertFalse(c.aborts or c.handler_errors)
            return [(len(p.outputs[0].token_ids), p.finished) for p in (first, last)], c.q
        finally:
            for task in readers:
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            await c.gen.aclose()
            if c.output_handler is not None:
                c.output_handler.cancel()
                await asyncio.gather(c.output_handler, return_exceptions=True)

    async def test_real_wait_then_nowait_with_merge(self):
        baseline, _ = await self.sequence(False)
        result, trace = await self.sequence(True)
        self.assertEqual(result, baseline)
        self.assertEqual(result, [(1, False), (5, True)])
        self.assertTrue(trace.dequeue_complete())
        self.assertEqual(trace.last_span[:4], (1, 2, 5, True))
        self.assertEqual(trace.last_span[4:], (None, None, None))

    async def test_optional_timing_does_not_control_delivery(self):
        trial = self.trial()
        for times in ((10, 11, 12), (10, 11, 9), (10,)):
            cls = observed_collector(trial.collector, replay.MARKER,
                                     clock_ns=iter(times).__next__)
            q = cls("delta", "synthetic")
            q.put(packet(self.packet_type, 2))
            q.put(packet(self.packet_type, 3, True))
            out = q.get_nowait()
            self.assertTrue(out.finished)
            self.assertEqual(len(out.outputs[0].token_ids), 5)
            if times == (10, 11, 12):
                self.assertEqual(q.last_span[4:], times)
            else:
                self.assertFalse(q.dequeue_complete())
                self.assertIsNone(q.last_span)

    async def test_overflow_preserves_terminal_output(self):
        result, trace = await self.sequence(True, limit=1)
        self.assertEqual(result, [(1, False), (5, True)])
        self.assertFalse(trace.dequeue_complete())
        self.assertIsNone(trace.last_span)
        self.assertEqual(trace.loss, "overflow")

    async def test_aggregate_flag_matters(self):
        for kind, expected in (("delta", 5), ("other", 3)):
            q = self.collector(kind)
            q.put(output=packet(self.packet_type, 2))
            q.put(packet(self.packet_type, 3, True))
            self.assertEqual(len(q.get_nowait().outputs[0].token_ids), expected)
            self.assertEqual(q.dequeue_complete(), kind == "delta")

    async def test_duplicate_read_and_pending_close(self):
        q = self.collector()
        q.put(packet(self.packet_type, 2))
        q.get_nowait()
        span = q.last_span
        self.assertIsNone(q.get_nowait())
        self.assertIs(q.last_span, span)
        q.put(packet(self.packet_type, 0, True))
        q.close()
        self.assertFalse(q.dequeue_complete())
        self.assertEqual(q.loss, "incomplete")

    async def test_cancellation_and_error_keep_native_behavior(self):
        q = self.collector()
        reader = asyncio.create_task(q.get())
        await asyncio.sleep(0)
        reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reader
        self.assertFalse(q.dequeue_complete())
        other = self.collector()
        problem = RuntimeError()
        other.put(problem)
        with self.assertRaises(RuntimeError) as caught:
            other.get_nowait()
        self.assertIs(caught.exception, problem)
        self.assertFalse(other.dequeue_complete())

    async def test_marker_and_schema_errors_do_not_swallow_objects(self):
        for value in (replay.MARKER, NS()):
            q = self.collector()
            q.put(value)
            self.assertIs(await q.get(), value)
            self.assertIsNone(q.last_span)
            self.assertFalse(q.dequeue_complete())

    async def test_two_independent_streams(self):
        a, b = self.collector(), self.collector()
        for i in range(512):
            a.put(packet(self.packet_type, 1))
            b.put(packet(self.packet_type, 3, i == 511))
            a.put(packet(self.packet_type, 0, i == 511))
            b.get_nowait()
            a.get_nowait()
            self.assertEqual(a.last_span[:3], (2*i, 2*i+1, 1))
            self.assertEqual(b.last_span[:3], (i, i, 3))
        self.assertTrue(a.dequeue_complete() and b.dequeue_complete())
