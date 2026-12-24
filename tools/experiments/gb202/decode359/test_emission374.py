# SPDX-License-Identifier: MIT
"""CPU-only probes. Read pinned methods into memory without importing vLLM."""
import __future__
import ast
import hashlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.emission374 import Emissions

SOURCE = os.environ.get("NEURO_R43_OUTPUT_PROCESSOR")
PIN = "2ebe108d90d38c6a0c65d1b34d1d6c3f9aba33224e340acd590cf922be1ef201"
KIND = NS(DELTA=1, FINAL_ONLY=2)
FINISH = NS(STOP=1, ABORT=2, ERROR=3)


def core(slot, size, last=False):
    return NS(request_id=slot, new_token_ids=[0] * size, error=None,
              pooling_output=None, finish_reason=FINISH.STOP if last else None,
              finished=last, stop_reason=None, kv_transfer_params=None,
              ec_transfer_params=None, routed_experts=None, prefill_stats=None,
              spec_decode_metrics=None, new_logprobs=None, new_sampling_mask=None)


def formed(size, finished=False):
    return NS(outputs=[NS(token_ids=[0] * size)], finished=finished)


class ConsumerTests(unittest.TestCase):
    def setUp(self):
        self.state = NS(n=1, output_kind=1, parent_req=None, streaming_input=False)

    def test_consumption_releases_capacity_and_requires_both_finals(self):
        observer = Emissions(2, capacity=1)
        for i in range(512):
            for slot in (0, 1):
                last = i == 511
                observer.record(slot, float(i), not i, self.state, core(slot, 1, last),
                                formed(1, last), 1)
                self.assertFalse(observer.formation_complete())
                item = observer.take()
                self.assertEqual((item.slot, item.step, item.finished), (slot, i, last))
                self.assertIsNone(observer.take())
                self.assertEqual(observer.formation_complete(), last and slot == 1)

    def test_overflow_is_permanent_for_this_run(self):
        observer = Emissions(1, capacity=1)
        observer.record(0, 1., True, self.state, core(0, 2), formed(2), 1)
        observer.record(0, 2., False, self.state, core(0, 1, True), formed(1, True), 1)
        self.assertEqual(observer.take().kept, 2)
        self.assertEqual(observer.loss, "overflow")
        self.assertFalse(observer.formation_complete())

    def test_empty_final_is_a_formed_output_and_ends_the_slot(self):
        observer = Emissions(1)
        observer.record(0, 1., True, self.state, core(0, 1), formed(1), 1)
        observer.record(0, 2., False, self.state, core(0, 0, True), formed(0, True), 1)
        observer.take()
        self.assertEqual(observer.take().formed, 0)
        self.assertTrue(observer.formation_complete())
        observer.record(0, 3., False, self.state, core(0, 1), formed(1), 1)
        self.assertFalse(observer.formation_complete())
        self.assertEqual(observer.loss, "sequence")

    def test_unsupported_streams_do_not_produce_evidence(self):
        for field, value in (("output_kind", 2), ("n", 2), ("streaming_input", True)):
            observer = Emissions(1)
            state = NS(**{**vars(self.state), field: value})
            observer.record(0, 1., True, state, core(0, 0, True), formed(0, True), 1)
            self.assertEqual(observer.loss, "unsupported")
            self.assertIsNone(observer.take())

    def test_reject_bad_count_missing_prefill_and_unrecognized_fields(self):
        for expected, first, output in (("accounting", True, formed(1, True)),
                                        ("sequence", False, formed(2, True)),
                                        ("schema", True, NS())):
            observer = Emissions(1)
            observer.record(0, 1., first, self.state, core(0, 2, True), output, 1)
            self.assertEqual(observer.loss, expected)
            self.assertFalse(observer.formation_complete())

    def test_snapshot_is_immutable_and_does_not_alias_request_output(self):
        observer = Emissions(1)
        output = formed(2)
        observer.record(0, 1., True, self.state, core(0, 2), output, 1)
        output.outputs[0].token_ids.extend([0, 0])
        row = observer.take()
        self.assertEqual(row.formed, 2)
        with self.assertRaises(AttributeError):
            row.formed = 4
        self.assertFalse(observer.formation_complete())


def pinned_methods(instrument):
    raw = Path(SOURCE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("unrecognized r43 source")
    text = raw.decode()
    if instrument:
        # Capture the state before process_outputs clears it, and record once
        # after formatting, including the branch that emits no RequestOutput.
        call = ("self.capture.record(self.slots.get(id(req_state)), engine_core_timestamp, "
                "was_prefill, req_state, engine_core_output, request_output, "
                "RequestOutputKind.DELTA)\n")
        for anchor, prefix in (
            ("            # 1) Compute stats for this iteration.",
             "            was_prefill = req_state.is_prefilling\n"),
            ("                if req_state.queue is not None:\n"
             "                    # AsyncLLM: put into queue", "                " + call),
            ("            # Free completed requests.", "            else:\n                " + call),
        ):
            if text.count(anchor) != 1:
                raise ValueError("unexpected hook location")
            text = text.replace(anchor, prefix + anchor)
    needed = {"RequestState": {"make_request_output", "_new_completion_output"},
              "OutputProcessor": {"process_outputs", "_trim_surplus_tokens"}}
    classes = []
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef) and node.name in needed:
            node.body = [f for f in node.body if isinstance(f, ast.FunctionDef)
                         and f.name in needed[node.name]]
            assert {f.name for f in node.body} == needed[node.name]
            classes.append(node)
    env = dict(RequestOutputKind=KIND, FinishReason=FINISH,
               CompletionOutput=NS, OutputProcessorOutput=NS)
    tree = ast.Module(body=classes, type_ignores=[])
    exec(compile(tree, "r43-pinned-methods", "exec",
                 flags=__future__.annotations.compiler_flag), env)
    return env["RequestState"], env["OutputProcessor"]


class FakeDecoder:
    def __init__(self):
        self.output_token_ids = []
        self.stop_after = None

    def num_output_tokens(self):
        return len(self.output_token_ids)

    def update(self, ids, stop):
        self.output_token_ids.extend(ids[:self.stop_after])
        return "synthetic-stop" if self.stop_after is not None else None

    def get_next_output_text(self, finished, delta):
        return ""


def replay(instrument, capacity=8, queued=False):
    State, Processor = pinned_methods(instrument)
    state, handler = State(), Processor()
    pending = []
    state.__dict__.update(queue=NS(put=pending.append) if queued else None, external_req_id=0,
                          is_prefilling=True, remote_prefill_cached_tokens=None,
                          n=1, parent_req=None, streaming_input=False, output_kind=KIND.DELTA,
                          sent_tokens_offset=0, stream_interval=4, request_index=0,
                          sampling_mask_chunks=[], routed_experts_chunks=[],
                          spec_decode_metrics=None, detokenizer=FakeDecoder(),
                          logprobs_processor=NS(update_from_output=lambda *_: None,
                                                logprobs=None, cumulative_logprob=None))
    state._weight_version_spans = lambda: None
    state._new_request_output = lambda _, outputs, finished, *a, **k: NS(
        outputs=outputs, finished=finished)
    handler.capture = Emissions(1, capacity)
    handler.slots = {id(state): 0}
    handler.request_states = {0: state}
    handler.tracing_enabled = False
    handler._update_stats_from_output = handler._update_stats_from_finished = lambda *_: None
    handler._finish_request = lambda *_: None
    results = []
    for i, size in enumerate((1, 2, 3)):
        if i == 2:
            state.detokenizer.stop_after = 1
        event = core(0, size)
        result = handler.process_outputs([event], 1.0 + i)
        outputs = pending if queued else result.request_outputs
        results.append((len(event.new_token_ids), event.finish_reason,
                        [(len(o.outputs[0].token_ids), o.finished) for o in outputs],
                        len(result.reqs_to_abort)))
        pending.clear()
    return results, handler.capture


@unittest.skipUnless(SOURCE, "requires pinned r43 output_processor.py")
class PinnedTests(unittest.TestCase):
    def test_stop_after_a_buffered_step(self):
        baseline, _ = replay(False)
        outputs, observer = replay(True)
        self.assertEqual(baseline, outputs)
        self.assertEqual(outputs, [(1, None, [(1, False)], 0),
                                   (2, None, [], 0), (1, None, [(3, True)], 1)])
        rows = [observer.take() for _ in range(3)]
        self.assertEqual([(r.prefilling, r.kept, r.formed, r.finished) for r in rows],
                         [(True, 1, 1, False), (False, 2, None, False), (False, 1, 3, True)])
        self.assertTrue(observer.formation_complete())

    def test_loss_does_not_change_formatted_result(self):
        baseline, _ = replay(False)
        outputs, observer = replay(True, capacity=1)
        self.assertEqual(baseline, outputs)
        self.assertEqual(observer.loss, "overflow")
        self.assertFalse(observer.formation_complete())

    def test_async_handoff_has_same_formed_counts_before_any_merge(self):
        baseline, _ = replay(False, queued=True)
        outputs, observer = replay(True, queued=True)
        self.assertEqual(baseline, outputs)
        self.assertEqual([observer.take().formed for _ in range(3)], [1, None, 3])
        self.assertTrue(observer.formation_complete())
