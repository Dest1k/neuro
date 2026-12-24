# SPDX-License-Identifier: MIT
"""Actual r43 RequestOutputCollector put/get with bounded drain metadata."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from coalesce376 import CoalescedObserver

SOURCE = Path("/home/jericho/.jericho/session-handoffs/rotation-20261217-1707/live/sol-window-20261218/analysis-r43/src/api/v1/engine/output_processor.py")
SOURCE_SHA256 = "2ebe108d90d38c6a0c65d1b34d1d6c3f9aba33224e340acd590cf922be1ef201"
CLOCK = "host:monotonic"


class FixtureOutput:
    def __init__(self, tokens, *, finish_reason=None, generation=1):
        self.new_token_ids = list(range(tokens))
        self.finish_reason = finish_reason
        self.finished = finish_reason is not None
        self.generation = generation

    def add(self, other, aggregate):
        self.new_token_ids.extend(other.new_token_ids)
        self.finished = self.finished or other.finished


def output(tokens, *, finish=False, generation=1):
    return FixtureOutput(tokens, finish_reason="stop" if finish else None,
                         generation=generation)


class Coalesce376Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = SOURCE.read_bytes()
        if sha256(raw).hexdigest() != SOURCE_SHA256:
            raise RuntimeError("unexpected output_processor source")
        tree = ast.parse(raw)
        definition = next(node for node in tree.body
                          if isinstance(node, ast.ClassDef)
                          and node.name == "RequestOutputCollector")
        namespace = dict(asyncio=__import__("asyncio"),
                         RequestOutput=FixtureOutput,
                         RequestOutputKind=SimpleNamespace(DELTA="DELTA"),
                         PoolingRequestOutput=type("PoolingRequestOutput", (), {}))
        exec(compile(ast.Module(body=[definition], type_ignores=[]),
                     "output_processor.py", "exec"), namespace)
        cls.collector_class = namespace["RequestOutputCollector"]
        cls.kind = SimpleNamespace(DELTA="DELTA")

    def observer(self, *, max_pending=32, generation=1):
        return CoalescedObserver(
            collector_factory=lambda: self.collector_class(self.kind, "opaque"),
            clock_id=CLOCK, generation=generation, max_pending=max_pending)

    def test_two_puts_merge_and_drain_once(self):
        observer = self.observer()
        self.assertIsNotNone(observer.offer(output(2), iteration_index=0))
        self.assertIsNotNone(observer.offer(output(3), iteration_index=1))
        event = observer.drain(110)
        self.assertEqual(event["kind"], "group")
        self.assertEqual(event["first_ordinal"], 0)
        self.assertEqual(event["last_ordinal"], 1)
        self.assertEqual(event["merged_count"], 2)
        self.assertEqual(event["tokens_after_truncation"], 5)
        self.assertTrue(event["generator_delivery"])
        self.assertEqual(event["client_visibility"], "not-proven")
        visible = observer.visible(event, 120)
        self.assertEqual(visible["status"], "visible")
        self.assertEqual(visible["lag_from_transmit_ns"], 10)
        self.assertFalse(visible["sse_proven"])
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_empty_final_is_drained_explicitly(self):
        observer = self.observer()
        observer.offer(output(0, finish=True), iteration_index=0)
        event = observer.drain(110)
        self.assertEqual(event["kind"], "final")
        self.assertTrue(event["last_step"])
        self.assertFalse(event["first_group"])
        self.assertEqual(event["tokens_after_truncation"], 0)
        observer.visible(event, 120)
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_first_nonempty_group_after_empty_span_is_first(self):
        observer = self.observer()
        observer.offer(output(0), iteration_index=0)
        empty = observer.drain(110)
        self.assertFalse(empty["first_group"])
        observer.visible(empty, 120)
        observer.offer(output(2), iteration_index=1)
        first = observer.drain(110)
        self.assertTrue(first["first_group"])
        observer.visible(first, 120)
        observer.offer(output(1), iteration_index=2)
        later = observer.drain(110)
        self.assertFalse(later["first_group"])
        observer.visible(later, 120)

    def test_two_collectors_keep_flows_independent(self):
        first = self.observer()
        second = self.observer()
        first.offer(output(2), iteration_index=0)
        second.offer(output(3), iteration_index=0)
        first_event = first.drain(110)
        second_event = second.drain(110)
        self.assertEqual(first_event["tokens_after_truncation"], 2)
        self.assertEqual(second_event["tokens_after_truncation"], 3)
        self.assertEqual(first_event["first_ordinal"], second_event["first_ordinal"])
        first.visible(first_event, 120)
        second.visible(second_event, 120)
        self.assertEqual(first.bounded_result()["status"], "bounded")
        self.assertEqual(second.bounded_result()["status"], "bounded")

    def test_close_with_pending_output_is_not_delivery(self):
        observer = self.observer()
        observer.offer(output(2), iteration_index=0)
        observer.close()
        self.assertEqual(observer.bounded_result()["status"], "unknown")
        self.assertEqual(observer.bounded_result()["reason"], "pending-not-drained")

    def test_desynchronized_ordinal_is_rejected(self):
        observer = self.observer()
        dropped = observer.offer(output(2), iteration_index=0, step_index=4)
        self.assertIsNone(dropped)
        self.assertEqual(observer.bounded_result()["reason"], "desync")

    def test_thirty_third_pending_output_is_rejected_without_blocking(self):
        observer = self.observer(max_pending=2)
        observer.offer(output(1), iteration_index=0)
        observer.offer(output(1), iteration_index=1)
        dropped = observer.offer(output(1), iteration_index=2)
        self.assertIsNone(dropped)
        self.assertEqual(observer.bounded_result()["status"], "unknown")
        self.assertEqual(observer.bounded_result()["reason"], "observation-lost")

    def test_long_sequence_drains_in_bounded_spans(self):
        observer = self.observer(max_pending=32)
        accepted = 0
        for index in range(1000):
            self.assertIsNotNone(observer.offer(output(2), iteration_index=index))
            accepted += 1
            if accepted % 31 == 0:
                event = observer.drain(110)
                observer.visible(event, 120)
        observer.visible(observer.drain(110), 120)
        self.assertEqual(observer.bounded_result()["status"], "bounded")
        self.assertEqual(observer.bounded_result()["visible_count"], 1000)
        self.assertEqual(observer.bounded_result()["visible_tokens"], 2000)
        self.assertLessEqual(observer.max_pending, 32)

    def test_reset_rejects_stale_generation(self):
        observer = self.observer()
        observer.reset()
        stale_output = output(1)
        stale_output.generation = 1
        dropped = observer.offer(stale_output, iteration_index=0)
        self.assertIsNone(dropped)
        observer.reset()
        fresh_output = output(1)
        fresh_output.generation = observer.generation
        fresh = observer.offer(fresh_output, iteration_index=0)
        self.assertIsNotNone(fresh)
        observer.visible(observer.drain(110), 120)
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_visibility_before_drain_is_unknown(self):
        observer = self.observer()
        observer.offer(output(1), iteration_index=0)
        event = observer.drain(110)
        result = observer.visible(event, 109)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(observer.bounded_result()["status"], "unknown")

    def test_clock_mismatch_is_rejected(self):
        observer = self.observer()
        dropped = observer.offer(output(1), iteration_index=0, clock_id="other-clock")
        self.assertIsNone(dropped)
        self.assertEqual(observer.bounded_result()["reason"], "clock-mismatch")

    def test_report_binds_actual_collector_and_pre_sse_boundary(self):
        report = json.loads((REPO / "reports" / "coalesce376-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "coalesce376.v1")
        self.assertEqual(report["task_id"], "NEURO-COALESCE376-20261224")
        self.assertTrue(report["actual_collector_methods_executed"])
        self.assertTrue(report["bounded_metadata_per_collector"])
        self.assertFalse(report["transmitted_objects_modified"])
        self.assertFalse(report["text_or_original_ids_recorded"])
        self.assertTrue(report["pre_sse_boundary_explicit"])
        self.assertTrue(report["overflow_loses_bounded_property"])
        self.assertFalse(report["hardware_used"])


if __name__ == "__main__":
    unittest.main()
