"""STEPKEY1. Pinned r43 definitions and synthetic inputs, no client implementation."""

import __future__

import argparse
import ast
import asyncio
import enum
import json
import sys
from collections import defaultdict, deque
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS
from typing import cast

if not __debug__:
    raise RuntimeError("Run with assertions enabled")


# Only the four files referenced by this probe need be present.
DIGESTS = {
    "__init__.py": "733a21948cc1b6ff4e00907120febd0e4eac993eab19474b3ac8a801497c4115",
    "input_processor.py": "97f66659814177d3f7b72b959f09201cbdd1794de21ec1542fe8970f18a1a2b6",
    "output_processor.py": "2ebe108d90d38c6a0c65d1b34d1d6c3f9aba33224e340acd590cf922be1ef201",
    "async_llm.py": "1ae2a81f39dc56f7136ec9aa19aedc4dd2d3f39601228f00a43d2d18687009a9",
}


ADMISSION_METHODS = (
    "check_admission",
    "_record_admission_rejection",
    "get_num_unfinished_requests",
    "get_num_queued_tokens",
)


def load_snapshot(root, *, generation=False):
    global DEFINITIONS
    files = {}
    for name, digest in DIGESTS.items():
        raw = (root / "v1" / "engine" / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"r43 source mismatch: {name}")
        files[name] = raw
    trees = {name: ast.parse(raw, filename=name) for name, raw in files.items()}
    codes = []

    def definition(parent, name):
        (node,) = [n for n in parent.body if getattr(n, "name", None) == name]
        return node

    engine = definition(trees["async_llm.py"], "AsyncLLM")
    methods = [definition(engine, "abort"), definition(engine, "_run_output_handler")]
    if generation:
        methods.append(definition(trees["async_llm.py"], "InputStreamError"))
        methods.extend(
            definition(engine, name) for name in ("generate", "add_request", "_add_request")
        )
        methods.extend(definition(engine, name) for name in ADMISSION_METHODS)
    init = trees["__init__.py"]
    (strings,) = [
        n
        for n in init.body
        if isinstance(n, ast.Assign)
        and getattr(n.targets[0], "id", None) == "FINISH_REASON_STRINGS"
    ]
    for name, nodes in (
        ("__init__.py", [strings, definition(init, "FinishReason")]),
        (
            "output_processor.py",
            [
                definition(trees["output_processor.py"], x)
                for x in ("RequestOutputCollector", "RequestState", "OutputProcessor")
            ],
        ),
        (
            "input_processor.py",
            [
                definition(
                    definition(trees["input_processor.py"], "InputProcessor"), "assign_request_id"
                )
            ],
        ),
        ("async_llm.py", methods),
    ):
        # Keep decorators, control flow and bodies intact. Do not import vLLM.
        module = ast.Module(body=nodes, type_ignores=[])
        assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(module))

        codes.append(
            compile(
                module, name, "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True
            )
        )
    DEFINITIONS = tuple(codes)


class Tokens:
    def __init__(self):
        self.output_token_ids = []

    def num_output_tokens(self):
        return len(self.output_token_ids)

    def update(self, ids, stop):
        self.output_token_ids.extend(ids)

    def get_next_output_text(self, finished, delta):
        return ""


class RequestOutput(NS):
    pass


class PoolingOutput:
    pass


STREAM_FINISHED = object()
CompletionOutput = OutputProcessorOutput = NS
RequestOutputKind = NS(DELTA="delta", FINAL_ONLY="final")
IncrementalDetokenizer = NS(from_new_request=lambda **kw: Tokens())
LogprobsProcessor = NS(
    from_new_request=lambda **kw: NS(
        logprobs=None,
        cumulative_logprob=None,
        prompt_logprobs=None,
        prompt_token_id_logprobs=None,
        update_from_output=lambda row: None,
    )
)


def make_scope(values, disabled, errors):
    # Fresh globals per case. Class methods and their closures share only this namespace.
    scope = {
        "__name__": "r43_synthetic",
        "enum": enum,
        "cast": cast,
        "deque": deque,
        "defaultdict": defaultdict,
        "asyncio": asyncio,
        "STREAM_FINISHED": STREAM_FINISHED,
        "RequestOutput": RequestOutput,
        "PoolingOutput": PoolingOutput,
        "CompletionOutput": CompletionOutput,
        "OutputProcessorOutput": OutputProcessorOutput,
        "RequestOutputKind": RequestOutputKind,
        "IncrementalDetokenizer": IncrementalDetokenizer,
        "LogprobsProcessor": LogprobsProcessor,
        "length_from_prompt_token_ids_or_embeds": lambda ids, embeds: len(ids),
        "as_list": list,  # Only for isolated list controls. Also call abort_requests directly.
        "envs": NS(
            VLLM_DISABLE_REQUEST_ID_RANDOMIZATION=disabled, VLLM_V1_OUTPUT_PROC_CHUNK_SIZE=2
        ),
        "random_uuid": values.popleft,
        "LoRARequestStates": lambda stats: NS(
            request_finished=lambda key, name: None, update_scheduler_stats=lambda stats: None
        ),
        "logger": NS(
            warning_once=lambda msg: None, exception=lambda msg: errors.append(sys.exception())
        ),
        "get_elastic_ep_rank_retired": lambda: False,
    }
    for code in DEFINITIONS:
        exec(code, scope)  # noqa: S102 - full definitions from hash-pinned bytes
    return scope


def make_runtime(values, disabled, errors):
    scope = make_scope(values, disabled, errors)
    return NS(
        envs=scope["envs"],
        Input=type("Input", (), {"assign_request_id": scope["assign_request_id"]}),
        OutputProcessor=scope["OutputProcessor"],
        Collector=type("Collector", (Record, scope["RequestOutputCollector"]), {}),
        FinishReason=scope["FinishReason"],
        abort=scope["abort"],
        handler=scope["_run_output_handler"],
    )


def project(out):
    if out is None or out is STREAM_FINISHED:
        return None if out is None else "STREAM_FINISHED"
    if isinstance(out, Exception):
        return type(out).__name__
    (completion,) = out.outputs
    assert out.finished
    return [
        out.request_id,
        completion.finish_reason,
        list(completion.token_ids),
        list(out.prompt_token_ids),
    ]


class Record:
    """Keep the original object and a separate value snapshot at put time."""

    puts = 0
    written = None
    snapshot = None

    def put(self, value):
        self.puts += 1
        assert self.puts == 1
        self.written = value
        self.snapshot = project(value)
        super().put(value)

    def view(self):
        assert self.ready.is_set() == (self.output is not None) == bool(self.puts)
        assert self.output is self.written and project(self.output) == self.snapshot
        return project(self.output)

    def check_read(self):
        self.view()
        try:
            actual = self.get_nowait()
        except ValueError as exc:
            assert exc is self.written
            actual = exc
        else:
            assert not isinstance(self.written, Exception)
        assert actual is self.written and project(actual) == self.snapshot
        assert self.output is None and not self.ready.is_set()
        assert self.get_nowait() is None and not self.ready.is_set()


class Rejected(RuntimeError):
    pass


class Case:
    log_requests = False

    def __init__(self, mode="distinct"):
        # Full synthetic strings differ even in the matching-prefix control.
        prefixes = ["bbbbbbbb", "cccccccc", "bbbbbbbb" if mode == "prefix" else "aaaaaaaa"]
        values = deque(key + str(i) * 24 for i, key in enumerate(prefixes))
        assert mode in ("prefix", "disabled", "distinct")
        self.errors = []
        self.rt = make_runtime(values, mode == "disabled", self.errors)
        self.abort = self.rt.abort.__get__(self)
        p = self.output_processor = self.rt.OutputProcessor(None, log_stats=False)
        self.engine_core = NS(abort_requests_async=self.sink)
        self.calls, self.registration, self.q = [], [], {}
        self.reject = None
        for tag, external in [("A", "same"), ("N", "other"), ("B", "same")]:
            params = NS(
                extra_args=None,
                detokenize=False,
                output_kind=RequestOutputKind.FINAL_ONLY,
                stream_interval=None,
                max_tokens=1,
                top_p=1,
                n=1,
                temperature=0,
            )
            marker = {"A": 101, "B": 102, "N": 103}[tag]
            req = NS(
                request_id=external,
                external_req_id=None,
                prompt_token_ids=[marker],
                prompt_embeds=None,
                lora_request=None,
                sampling_params=params,
                arrival_time=0,
                resumable=False,
            )
            self.rt.Input.assign_request_id(req)
            assert req.external_req_id == external
            q = self.q[tag] = self.rt.Collector(params.output_kind, req.request_id)
            p.add_request(req, None, queue=q)
            self.registration.append(self.view())
        assert len(values) == (3 if mode == "disabled" else 0)
        check_registration(self.registration, mode)

    def view(self):
        p = self.output_processor
        keys = list(p.request_states)
        for key in keys:
            state = p.request_states[key]
            assert state.request_id == key == state.queue.request_id
            assert state.queue is self.q[next(t for t, q in self.q.items() if q.request_id == key)]
        return {
            "mapping": {k: list(v) for k, v in p.external_req_ids.items()},
            "states": keys,
            "slots": {t: q.view() for t, q in self.q.items()},
        }

    async def sink(self, ids):
        assert type(ids) is list
        self.calls.append(
            {"ids": list(ids), "at_entry": self.view(), "error": self.reject is not None}
        )
        if self.reject is not None:
            raise self.reject

    def rows(self, *tags):
        return [
            NS(
                request_id=self.q[t].request_id,
                new_token_ids=[{"A": 11, "B": 22, "N": 33}[t]],
                finish_reason=self.rt.FinishReason.STOP,
                finished=True,
                error=None,
                stop_reason=None,
                pooling_output=None,
                kv_transfer_params=None,
                ec_transfer_params=None,
                routed_experts=None,
                prefill_stats=None,
                spec_decode_metrics=None,
                new_sampling_mask=None,
            )
            for t in tags
        ]

    def stop(self, *tags):
        ret = self.output_processor.process_outputs(self.rows(*tags))
        assert not ret.reqs_to_abort and not ret.request_outputs

    def read(self):
        assert (
            not self.output_processor.request_states and not self.output_processor.external_req_ids
        )
        for q in self.q.values():
            q.check_read()


A, B, N = "same-bbbbbbbb", "same-aaaaaaaa", "other-cccccccc"
STOP = {
    "A": ["same", "stop", [11], [101]],
    "B": ["same", "stop", [22], [102]],
    "N": ["other", "stop", [33], [103]],
}
ABORT = {"A": ["same", "abort", [], [101]], "B": ["same", "abort", [], [102]]}


def check_registration(observed, mode):
    a, n = ("same", "other") if mode == "disabled" else (A, N)
    expected = [
        {"mapping": {"same": [a]}, "states": [a], "slots": {"A": None}},
        {"mapping": {"same": [a], "other": [n]}, "states": [a, n], "slots": {"A": None, "N": None}},
    ]
    if mode == "distinct":
        expected.append(
            {
                "mapping": {"same": [A, B], "other": [N]},
                "states": [A, N, B],
                "slots": {"A": None, "N": None, "B": None},
            }
        )
    else:
        expected.append(
            {
                "mapping": {"other": [n]},
                "states": [n],
                "slots": {"A": "STREAM_FINISHED", "N": None, "B": None},
            }
        )
    assert observed == expected


async def send(c, key, internal, expected, fail=False):
    # The original default is internal=False. No as_list stand-in on string paths.
    n = len(c.calls)
    c.reject = Rejected("synthetic") if fail else None
    try:
        if internal:
            ret = await c.abort(key, internal=True)
        else:
            ret = await c.abort(key)
    except Rejected as exc:
        assert fail and exc is c.reject
    else:
        assert not fail and ret is None
    finally:
        c.reject = None
    assert len(c.calls) == n + 1
    assert c.calls[-1] == {"ids": expected, "at_entry": c.view(), "error": fail}


async def distinct(key, internal, early, wanted, fail):
    c = Case()
    p = c.output_processor
    assert c.view() == {
        "mapping": {"same": [A, B], "other": [N]},
        "states": [A, N, B],
        "slots": {"A": None, "B": None, "N": None},
    }
    original = p.request_states.copy()
    if early:
        c.stop("A")
        assert c.view() == {
            "mapping": {"same": [B], "other": [N]},
            "states": [N, B],
            "slots": {"A": STOP["A"], "B": None, "N": None},
        }
    before = c.view()
    await send(c, key, internal, wanted, fail)
    after = c.view()
    remaining = [i for i in before["mapping"]["same"] if i not in wanted]
    assert after["mapping"] == ({"same": remaining, "other": [N]} if remaining else {"other": [N]})
    assert after["states"] == [i for i in before["states"] if i not in wanted]
    slots = {"A": STOP["A"] if early else None, "B": None, "N": None}
    for i in wanted:
        tag = {A: "A", B: "B"}[i]
        slots[tag] = ABORT[tag]
    assert after["slots"] == slots
    held = {t: q.output for t, q in c.q.items() if q.output is not None}
    await send(c, key, internal, [])
    assert after == c.view()
    assert all(original[i] is obj for i, obj in p.request_states.items())
    # Reverse the application order. Include a late row for every removed key.
    c.stop("B", "N", "A")
    final = c.view()
    assert final["slots"] == {t: slots[t] or STOP[t] for t in slots}
    assert all(c.q[t].output is out for t, out in held.items())
    assert all(q.puts == 1 for q in c.q.values())
    c.read()
    return {
        "argument": key,
        "internal": internal,
        "first_stopped": early,
        "before": before,
        "calls": c.calls,
        "final": final,
    }


async def repeated_list(c):
    try:
        await c.abort([A, A], internal=True)
    except ValueError as exc:
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        line = tb.tb_lineno
        assert tb.tb_frame.f_code.co_filename == "output_processor.py" and line == 624
    else:
        raise AssertionError("Expected list.remove failure")
    broken = c.view()
    assert not c.calls and broken == {
        "mapping": {"same": [B], "other": [N]},
        "states": [A, N, B],
        "slots": {"A": None, "B": None, "N": None},
    }
    await send(c, "same", False, [B])
    assert c.view() == {
        "mapping": {"other": [N]},
        "states": [A, N],
        "slots": {"A": None, "B": ABORT["B"], "N": None},
    }
    return {
        "error": "ValueError",
        "line": line,
        "calls_before_followup": 0,
        "partial": broken,
        "following_external": c.calls[0],
    }


async def collision(mode):
    c = Case(mode)
    k, n = ("same", "other") if mode == "disabled" else (A, N)
    assert c.q["A"].request_id == c.q["B"].request_id == k
    assert c.q["A"] is not c.q["B"]
    assert c.registration[1]["mapping"] == {"same": [k], "other": [n]}
    assert c.view() == {
        "mapping": {"other": [n]},
        "states": [n],
        "slots": {"A": "STREAM_FINISHED", "B": None, "N": None},
    }
    await send(c, "same", False, [])
    await send(c, k, True, [])
    c.stop("A", "N", "B")
    final = c.view()
    assert final["slots"] == {"A": "STREAM_FINISHED", "B": None, "N": STOP["N"]}
    c.read()
    return {
        "keys": {t: q.request_id for t, q in c.q.items()},
        "registration": c.registration,
        "calls": c.calls,
        "final": final,
    }


async def original():
    cases = {}
    for case, key, internal, early, wanted in (
        ("external", "same", False, False, [A, B]),
        ("internal_A", A, True, False, [A]),
        ("internal_B", B, True, False, [B]),
        ("after_A_external", "same", False, True, [B]),
        ("after_A_internal_A", A, True, True, []),
        ("after_A_internal_B", B, True, True, [B]),
        ("external_as_internal", "same", True, False, []),
        ("internal_as_external", A, False, False, []),
        ("duplicate_external_list", ["same", "same"], False, False, [A, B]),
    ):
        cases[case] = await distinct(key, internal, early, wanted, False)
        if wanted and isinstance(key, str):
            cases[case + "_fault"] = await distinct(key, internal, early, wanted, True)
            observed = cases[case + "_fault"]
            assert observed["calls"][0]["error"]
            first, repeat = observed["calls"]
            assert dict(observed, calls=[dict(first, error=False), repeat]) == cases[case]
    assert len(cases) == 14
    partial = await repeated_list(Case())
    # Control independently of the missing as_list helper.
    external = Case()
    assert external.output_processor.abort_requests(["same", "same"], False) == [A, B]
    assert external.view() == cases["duplicate_external_list"]["calls"][0]["at_entry"]
    internal = Case()
    try:
        internal.output_processor.abort_requests([A, A], True)
    except ValueError:
        assert internal.view() == partial["partial"]
    else:
        raise AssertionError("Expected duplicate internal list failure")
    return {
        "registration": Case().registration,
        "distinct": cases,
        "repeated_internal_list": partial,
        "direct_list_controls_match": True,
        "disabled": await collision("disabled"),
        "same_prefix": await collision("prefix"),
    }


async def late_stop(order, width, partial):
    """Match the live objects at hand-off. Only the reverse index differs."""
    c = Case()
    if partial:
        await repeated_list(c)
    else:
        await send(c, B, True, [B])
    before = c.view()
    assert before["states"] == [A, N] and before["slots"] == {"A": None, "N": None, "B": ABORT["B"]}
    assert before["mapping"] == ({"other": [N]} if partial else {"same": [A], "other": [N]})
    c.rt.envs.VLLM_V1_OUTPUT_PROC_CHUNK_SIZE = width
    c.log_stats = False
    c.output_handler = c.logger_manager = None
    c.renderer = NS(mm_processor_cache=None)
    envelope = NS(outputs=c.rows(*order), timestamp=0, weight_version=None, scheduler_stats=None)
    waiting = asyncio.get_running_loop().create_future()
    parked = asyncio.get_running_loop().create_future()

    async def get_output():
        nonlocal envelope
        if envelope is not None:
            value, envelope = envelope, None
            return value
        waiting.set_result(None)
        return await parked

    c.engine_core.get_output_async = get_output
    c.rt.handler(c)
    task = c.output_handler
    try:
        # A failed handler returns. A healthy one parks on the next input.
        done, _ = await asyncio.wait(
            (task, waiting), timeout=1, return_when=asyncio.FIRST_COMPLETED
        )
        if not done:
            raise TimeoutError("handler neither returned nor reached the next input")
        if partial:
            assert done == {task} and task.result() is None
            (error,) = c.errors
            assert type(error) is ValueError
            tb = error.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            assert tb.tb_frame.f_code.co_filename == "output_processor.py" and tb.tb_lineno == 922
        else:
            assert done == {waiting} and not c.errors, c.errors
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        for future in (waiting, parked):
            if not future.done():
                future.cancel()

    after = c.view()
    assert [call["ids"] for call in c.calls] == [[B]]
    affected = partial and order[0] == "A"
    assert after["slots"] == {
        "A": STOP["A"],
        "B": ABORT["B"],
        "N": "ValueError" if affected else STOP["N"],
    }
    assert after["states"] == ([N] if affected else [])
    expected_map = {"same": []} if partial else {}
    if affected:
        assert c.q["N"].written is error
        expected_map["other"] = [N]
    assert after["mapping"] == expected_map
    for q in c.q.values():
        assert q.puts == 1
        q.check_read()
    return {
        "order": order,
        "width": width,
        "partial": partial,
        "handler_error": type(c.errors[0]).__name__ if c.errors else None,
        "next_input": not waiting.cancelled(),
        "states": after["states"],
        "mapping": after["mapping"],
        "reads": {tag: q.snapshot for tag, q in c.q.items()},
    }


async def suite(original_only):
    initial = asyncio.all_tasks()
    report = await original()
    if not original_only:
        report["late_stop"] = [
            await late_stop(order, width, partial)
            for width in (1, 2)
            for order in ("AN", "NA")
            for partial in (False, True)
        ]
    assert asyncio.all_tasks() == initial
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument(
        "--original", action="store_true", help="Reproduce the original STEPKEY1 JSON"
    )
    args = parser.parse_args()
    load_snapshot(args.source_root)
    report = asyncio.run(suite(args.original))
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
