# SPDX-License-Identifier: MIT
"""CPU contracts for bounded post-truncation observation events."""
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from origin374 import Observer, counter_link

CLOCK = "host:monotonic"


def output(tokens, *, finish=False, prefill=False):
    return SimpleNamespace(
        new_token_ids=list(range(tokens)),
        finish_reason="stop" if finish else None,
        prefill_stats=SimpleNamespace() if prefill else None,
    )


class Origin374Tests(unittest.TestCase):
    def observer(self, limit=8):
        return Observer(clock_id=CLOCK, generation=1, queue_limit=limit)

    def test_first_group_has_distinct_step_publish_transmit_visible(self):
        observer = self.observer()
        event = observer.offer(output(4), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=7, flow=0)
        self.assertEqual(event["kind"], "group")
        self.assertTrue(event["first_group"])
        self.assertEqual(event["step_index"], 0)
        self.assertEqual(event["group_index"], 0)
        self.assertEqual(event["engine_outputs_timestamp_ns"], 100)
        self.assertEqual(event["published_ns"], 110)
        self.assertEqual(event["tokens_after_truncation"], 4)
        self.assertNotIn("new_token_ids", event)
        self.assertNotIn("request_id", event)
        observer.transmit(event, 120)
        visible = observer.visible(event, 130)
        self.assertEqual(visible["status"], "visible")
        self.assertEqual(visible["lag_from_transmit_ns"], 10)
        self.assertEqual(visible["lag_from_publish_ns"], 20)
        self.assertEqual(observer.bounded_result()["status"], "bounded")
        self.assertEqual(counter_link(event, "engine_core_output", observer), "linked")

    def test_prefill_unit_cannot_be_used_as_standard_itl_counter(self):
        observer = self.observer()
        event = observer.offer(output(1, prefill=True), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        self.assertEqual(event["counter_unit"], "first_token")
        observer.transmit(event, 120)
        observer.visible(event, 130)
        self.assertEqual(counter_link(event, "engine_core_output", observer), "unknown")

    def test_empty_step_does_not_end_cadence_and_final_empty_is_explicit(self):
        observer = self.observer()
        empty = observer.offer(output(0), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        self.assertEqual(empty["kind"], "empty")
        self.assertFalse(empty["first_group"])
        first = observer.offer(output(4), engine_outputs_timestamp_ns=100,
                               publish_ns=111, iteration_index=1, flow=0)
        self.assertTrue(first["first_group"])
        final = observer.offer(output(0, finish=True), engine_outputs_timestamp_ns=100,
                               publish_ns=112, iteration_index=2, flow=0)
        self.assertEqual(final["kind"], "final")
        self.assertTrue(final["last_step"])
        self.assertEqual(final["group_index"], 1)
        for event in (empty, first, final):
            observer.transmit(event, 120)
            observer.visible(event, 130)
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_two_flows_keep_independent_group_indices_and_order(self):
        observer = self.observer()
        first0 = observer.offer(output(2), engine_outputs_timestamp_ns=100,
                                publish_ns=110, iteration_index=0, flow=0)
        first1 = observer.offer(output(3), engine_outputs_timestamp_ns=100,
                                publish_ns=111, iteration_index=1, flow=1)
        second0 = observer.offer(output(4), engine_outputs_timestamp_ns=100,
                                 publish_ns=112, iteration_index=2, flow=0)
        self.assertEqual((first0["step_index"], first1["step_index"], second0["step_index"]),
                         (0, 0, 1))
        self.assertEqual((first0["group_index"], first1["group_index"], second0["group_index"]),
                         (0, 0, 1))
        for event in (first0, first1, second0):
            observer.transmit(event, 120)
            observer.visible(event, 130)
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_queue_overflow_is_nonblocking_and_loses_bounded_property(self):
        observer = self.observer(limit=1)
        observer.offer(output(1), engine_outputs_timestamp_ns=100,
                       publish_ns=110, iteration_index=0, flow=0)
        dropped = observer.offer(output(2), engine_outputs_timestamp_ns=100,
                                 publish_ns=111, iteration_index=1, flow=0)
        self.assertIsNone(dropped)
        self.assertEqual(observer.bounded_result()["status"], "unknown")
        self.assertEqual(observer.bounded_result()["reason"], "observation-lost")

    def test_stale_generation_and_reset_do_not_mix_traces(self):
        observer = self.observer()
        observer.reset()
        stale_output = output(1)
        stale_output.generation = 1
        stale = observer.offer(stale_output, engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        self.assertIsNone(stale)
        observer.reset()
        fresh = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        self.assertIsNotNone(fresh)
        observer.transmit(fresh, 120)
        observer.visible(fresh, 130)
        self.assertEqual(observer.bounded_result()["status"], "bounded")

    def test_clock_mismatch_is_unknown(self):
        observer = self.observer()
        dropped = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                                 publish_ns=110, iteration_index=0, flow=0,
                                 clock_id="other-clock")
        self.assertIsNone(dropped)
        self.assertEqual(observer.bounded_result()["status"], "unknown")
        self.assertEqual(observer.bounded_result()["reason"], "clock-mismatch")

    def test_visibility_before_transmission_is_rejected(self):
        observer = self.observer()
        event = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        observer.transmit(event, 120)
        visible = observer.visible(event, 119)
        self.assertEqual(visible["status"], "unknown")
        self.assertEqual(observer.bounded_result()["status"], "unknown")

    def test_missing_iteration_or_final_step_cannot_bound_decode(self):
        observer = self.observer()
        event = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=None, flow=0)
        observer.transmit(event, 120)
        observer.visible(event, 130)
        self.assertEqual(observer.bounded_result()["status"], "unknown")
        self.assertEqual(observer.bounded_result()["reason"], "incomplete-coverage")

    def test_counter_unit_must_be_proven_not_merely_similar(self):
        observer = self.observer()
        event = observer.offer(output(2), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        observer.transmit(event, 120)
        observer.visible(event, 130)
        self.assertEqual(counter_link(event, "token", observer), "unknown")

    def test_counter_link_rejects_stale_and_unvisible_events(self):
        observer = self.observer()
        stale = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        observer.reset()
        current = observer.offer(output(2), engine_outputs_timestamp_ns=100,
                                 publish_ns=110, iteration_index=0, flow=0)
        observer.transmit(current, 120)
        observer.visible(current, 130)
        self.assertEqual(observer.bounded_result()["status"], "bounded")
        self.assertEqual(counter_link(stale, "engine_core_output", observer), "unknown")
        unvisible = observer.offer(output(3), engine_outputs_timestamp_ns=100,
                                   publish_ns=131, iteration_index=1, flow=0)
        self.assertEqual(counter_link(unvisible, "engine_core_output", observer), "unknown")

    def test_transmit_preserves_queue_overflow_reason(self):
        observer = self.observer(limit=1)
        first = observer.offer(output(1), engine_outputs_timestamp_ns=100,
                               publish_ns=110, iteration_index=0, flow=0)
        observer.offer(output(2), engine_outputs_timestamp_ns=100,
                       publish_ns=111, iteration_index=1, flow=0)
        self.assertIsNone(observer.transmit(first, 120))
        self.assertEqual(observer.bounded_result()["reason"], "observation-lost")

    def test_report_binds_hook_nonblocking_and_lost_boundaries(self):
        report = json.loads((REPO / "reports" / "origin374-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "origin374.v1")
        self.assertEqual(report["task_id"], "NEURO-ORIGIN374-20261224")
        self.assertTrue(report["post_truncation_hook"])
        self.assertTrue(report["nonblocking_put_nowait"])
        self.assertFalse(report["text_or_token_ids_recorded"])
        self.assertFalse(report["original_request_ids_recorded"])
        self.assertTrue(report["queue_overflow_loses_bounded_property"])
        self.assertFalse(report["hardware_used"])


if __name__ == "__main__":
    unittest.main()
