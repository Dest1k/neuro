"""STEPSTREAM1. Replay two r43 chat generators and pass their SSE to the offline reader."""

import __future__

import argparse
import ast
import asyncio
import json
import sys
from dataclasses import dataclass, field
from hashlib import sha256
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny, model_validator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec_decode_usage as reader

if not __debug__:
    raise RuntimeError("Run with assertions enabled")

CHAT = "api/entrypoints/openai/chat_completion/"
ENGINE = "extraApi/entrypoints/serve/engine/"
BASE = "defaults/entrypoints/generate/base/serving.py"
DIGESTS = {
    "api/entrypoints/openai/chat_completion/serving.py": "a8675c76040bc4e7703415a175f092ebf45855b8207a803740d9dda6496c58b5",
    "api/entrypoints/openai/chat_completion/protocol.py": "130f105dcdb1e67d102c934f95e3d32e596d7b6a027e51b431a206266ffcb7c3",
    "api/entrypoints/serve/utils/api_utils.py": "b29d732a27c380419fd688c9534202dab2b6a1c546c3510ba67d3d562a7424f9",
    "api/v1/metrics/stats.py": "5c925d3c9ba8b81c52eac9cff74a2fe468d14cf710b581ab7eb5ca848450e4a6",
    "api/v1/engine/output_processor.py": "2ebe108d90d38c6a0c65d1b34d1d6c3f9aba33224e340acd590cf922be1ef201",
    "api/manifest.sha": "193db36d93311725463921f1028b276bbbe0431ff4aa3b689f207b7a3aa8008e",
    "defaults/entrypoints/generate/base/serving.py": "779bca23fdde29e926deffdc335a88cab960c29b9368b73fd6bf1b9da5c4d14d",
    "defaults/manifest.sha": "e3ac327b25605ee0630ba1b1ea1e008d7151475204326367e6a358ecb20694dd",
    "extraApi/entrypoints/serve/engine/serving.py": "e46693a37e9a8b1087c8cee8a1e2cb9a2ce3d052772e3771755ef59de0885cf4",
    "extraApi/entrypoints/serve/engine/protocol.py": "9d865d7006ed6ede3417f75444f8b5dcd82769165e703b140b45ed639d0c16a4",
    "extraApi/manifest.sha": "466a7f8940837b485f79fca49528f6b31ad5f94dc3d59a5cc1525e23dfd832d0",
    "api/v1/core/sched/scheduler.py": "ac2bd3f58cfb8f7b2e8ccb1c60b4d186a0445c10d11d8236962fb87c3ca1e323",
}


# Only the fields used on the no-parser, no-tools branch. These three types
# are absent from the source selection. Do not prescribe a production schema.
class DeltaMessage(BaseModel):
    role: str | None = None
    content: str | None = None


class PerRequestMetrics(BaseModel):
    model_config = ConfigDict(extra="allow")


SpeculativeDecodingMetrics = dict
ChatCompletionLogProbs = WeightVersionSpan = Any
time = NS(time=lambda: 123456)
logger = NS(exception=lambda *args: None)
GenerationError = type("GenerationError", (Exception,), {})


def snapshot(root):
    """Authenticate all three source selections before extracting whole definitions."""
    files = {}
    for name, digest in DIGESTS.items():
        raw = (root / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"r43 source mismatch: {name}")
        files[name] = raw
    trees = {}
    for name, raw in files.items():
        group, path = name.split("/", 1)
        if path == "manifest.sha":
            continue
        manifest = files[group + "/manifest.sha"].decode().splitlines()
        assert {p: h for h, p in (s.split() for s in manifest)}[path] == DIGESTS[name]
        trees[name] = ast.parse(raw, filename=name)

    # The extracted methods share this private namespace. One reader runs at a time.
    s = NS(
        __name__=__name__,
        dataclass=dataclass,
        field=field,
        HTTPStatus=HTTPStatus,
        json=json,
        Any=Any,
        ClassVar=ClassVar,
        Literal=Literal,
        BaseModel=BaseModel,
        ConfigDict=ConfigDict,
        Field=Field,
        model_validator=model_validator,
        SerializeAsAny=SerializeAsAny,
        DeltaMessage=DeltaMessage,
        PerRequestMetrics=PerRequestMetrics,
        SpeculativeDecodingMetrics=SpeculativeDecodingMetrics,
        ChatCompletionLogProbs=ChatCompletionLogProbs,
        WeightVersionSpan=WeightVersionSpan,
        time=time,
        logger=logger,
        GenerationError=GenerationError,
        resolve_finish_reason=resolve_finish_reason,
        maybe_filter_parallel_tool_calls=maybe_filter_parallel_tool_calls,
    )

    def emit(path, names, owner=None):
        nodes = trees[path].body
        if owner:
            (cls,) = [n for n in nodes if isinstance(n, ast.ClassDef) and n.name == owner]
            nodes = cls.body
        chosen = [n for n in nodes if getattr(n, "name", None) in names]
        assert len(chosen) == len(names) and {n.name for n in chosen} == set(names)
        mod = ast.Module(body=chosen, type_ignores=[])
        assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(mod))
        exec(  # noqa: S102 - full definitions from hash-pinned bytes
            compile(
                mod, path, "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True
            ),
            vars(s),
        )
        return {n.name: vars(s)[n.name] for n in chosen}

    emit(
        ENGINE + "protocol.py",
        (
            "OpenAIBaseModel",
            "ErrorInfo",
            "ErrorResponse",
            "PromptTokenUsageInfo",
            "CompletionTokenUsageInfo",
            "UsageInfo",
        ),
    )
    emit(
        CHAT + "protocol.py", ("ChatCompletionResponseStreamChoice", "ChatCompletionStreamResponse")
    )
    emit("api/v1/metrics/stats.py", ("RequestSpecDecodeMetrics",))
    emit("api/entrypoints/serve/utils/api_utils.py", ("should_include_usage",))
    emit(BASE, ("build_spec_decoding_metrics", "build_per_request_timing_metrics"))
    emit(CHAT + "serving.py", ("_make_prompt_tokens_details", "_make_completion_tokens_details"))
    methods = emit(
        CHAT + "serving.py",
        (
            "chat_completion_stream_generator_raw",
            "chat_completion_stream_generator",
            "get_chat_request_role",
        ),
        "OpenAIServingChat",
    )
    methods.update(
        emit(BASE, ("create_streaming_error_response", "_raise_if_error"), "GenerateBaseServing")
    )
    methods.update(emit(ENGINE + "serving.py", ("create_error_response",), "BaseServing"))
    # Resolve response annotations inside the pinned definitions, not the host module.
    for model in (
        s.ErrorResponse,
        s.UsageInfo,
        s.ChatCompletionResponseStreamChoice,
        s.ChatCompletionStreamResponse,
    ):
        model.model_rebuild(_types_namespace=vars(s))
    original = type("Original", (), methods)
    s.Case = type("Case", (Trial, original), {})
    s.original_spec = s.build_spec_decoding_metrics
    return s


def resolve_finish_reason(reason, request, tools):
    assert reason == "stop" and not tools
    return reason


def maybe_filter_parallel_tool_calls(choice, request):
    assert choice.delta.content and request.n == 1
    return choice


class Metadata:
    final_usage_info = None

    def __init__(self, events):
        self.events = events

    def __setattr__(self, key, value):
        if key == "final_usage_info":
            assert self.final_usage_info is None
            self.events.append("metadata")
        super().__setattr__(key, value)


TOTALS = (4, 5, 9)
SUMMARY = {
    "num_spec_steps": 2,
    "num_spec_tokens": 5,
    "num_draft_tokens": 10,
    "num_accepted_draft_tokens": 3,
    "mean_acceptance_length": 2.5,
    "draft_acceptance_rate": 0.3,
    "acceptance_histogram": [0, 1, 1, 0, 0, 0],
}
DETAIL = dict(SUMMARY, per_step_accepted=[1, 2], per_step_drafted=[5, 5])
EMPTY = {
    "num_spec_steps": 0,
    "num_spec_tokens": 5,
    "num_draft_tokens": 0,
    "num_accepted_draft_tokens": 0,
    "mean_acceptance_length": 1.0,
    "draft_acceptance_rate": 0.0,
    "acceptance_histogram": [0] * 6,
}
SPEC = {"none": None, "summary": SUMMARY, "detailed": DETAIL, "no_steps": EMPTY}
ERROR = {"error": {"message": "synthetic", "type": "fixture", "code": 0, "param": None}}
DONE = "data: [DONE]\n\n"
ORIGINAL_SHA = "040ce45ef06596e10633f1d052e04bd6716ac02863cc8e92f227b2483f8ed8d4"


class Trial:
    response_role = "assistant"
    parser_cls = system_fingerprint = None
    enable_per_request_metrics = enable_prompt_tokens_details = False
    _include_reasoning_tokens_details = enable_log_outputs = False

    def __init__(self, s, include, mode, level):
        self.api = s
        self.mode = mode
        self.events = []
        self.meta = Metadata(self.events)
        self.enable_force_include_usage = mode == "force"
        self.include = include or self.enable_force_include_usage
        self.continuous = self.include and mode in ("continuous", "force")
        self.req = NS(
            n=1,
            stream_options=NS(include_usage=include, continuous_usage_stats=mode == "continuous"),
            logprobs=False,
            return_prompt_text=False,
            return_token_ids=False,
            echo=False,
            add_generation_prompt=True,
            return_weight_versions=False,
            include_reasoning=True,
        )
        self.failure = None
        if mode in ("fault", "after_stop", "dump"):
            self.failure = RuntimeError(
                "synthetic serialization failure" if mode == "dump" else "synthetic source failure"
            )
        self.error_seen = False
        self.spec = None
        if level != "none":
            self.spec = s.RequestSpecDecodeMetrics.new(5)
            if level != "no_steps":
                self.spec.observe(5, 1, detailed=level == "detailed")
                self.spec.observe(5, 2, detailed=level == "detailed")
        self.expected = None if mode in ("first_only", "empty_tail") else SPEC[level]
        self.raw = self.last = None
        self.calls = []
        self.source = self.packets()
        self.args = (self.req, self.source, "synthetic", "test-model", [], None, self.meta)

    def error_factory(self, message, err_type, status_code, param):
        # The external error factory is unavailable. Verify its input by identity.
        assert not self.error_seen and message is self.failure and type(message) is RuntimeError
        self.error_seen = True
        return self.api.ErrorResponse(
            error=self.api.ErrorInfo(message="synthetic", type="fixture", code=0)
        )

    async def packets(self):
        for i, (text, tokens) in enumerate([("Первая", [11, 12]), (" группа", [21, 22, 23])]):
            if i and self.mode == "fault":
                self.events.append("source_error")
                raise self.failure
            metrics_index = 0 if self.mode == "first_only" else 1
            metrics = self.spec if i == metrics_index else None
            row = NS(
                index=0,
                text=text,
                token_ids=tokens,
                finish_reason="stop" if i else None,
                stop_reason=None,
                spec_decode_metrics=metrics,
            )
            self.last = NS(
                outputs=[row],
                prompt_token_ids=[1, 2, 3, 4],
                encoder_prompt_token_ids=None,
                num_cached_tokens=0,
                num_cache_creation_tokens=0,
                metrics=None,
            )
            self.events.append("group" + str(i + 1))
            yield self.last
        if self.mode == "after_stop":
            self.events.append("source_error")
            raise self.failure
        if self.mode == "empty_tail":
            self.last = NS(outputs=[], prompt_token_ids=None, metrics=None)
            self.events.append("empty_tail")
            yield self.last
        self.events.append("source_end")

    def chat_completion_stream_generator_raw(self, *args, **kwargs):
        # Retain this exact generator to inspect suspension before explicit cleanup.
        assert self.raw is None
        self.raw = super().chat_completion_stream_generator_raw(*args, **kwargs)
        return self.raw

    def build(self, res):
        assert res is self.last and not self.calls
        if self.mode == "empty_tail":
            assert not res.outputs
        else:
            assert res.outputs[0].spec_decode_metrics is (
                None if self.mode == "first_only" else self.spec
            )
        self.events.append("build")
        value = self.api.original_spec(res)
        assert value == self.expected
        self.calls.append(value)
        return value


def totals(s, info):
    if info is None:
        return None
    assert isinstance(info, s.UsageInfo) and not hasattr(info, "metrics")
    return (info.prompt_tokens, info.completion_tokens, info.total_tokens)


def examine(c, obj):
    """Observe the original yield frame, including the running token counter."""
    s = c.api
    frame = c.raw.ag_frame
    local = frame.f_locals
    assert local["last_res"] is c.last
    if isinstance(obj, s.ErrorResponse):
        assert frame.f_lineno == 958 and c.error_seen and obj.model_dump() == ERROR
        assert local["previous_num_tokens"] == ([5] if c.mode == "after_stop" else [2])
        return "error"
    assert isinstance(obj, s.ChatCompletionStreamResponse) and obj.id == "synthetic"
    if not obj.choices:
        assert frame.f_lineno == 919 and totals(s, obj.usage) == TOTALS
        assert local["previous_num_tokens"] == [5] and c.calls == [c.expected]
        assert (
            obj.metrics is None
            if c.expected is None
            else obj.metrics.speculative_decoding == c.expected
        )
        return "usage"
    (one,) = obj.choices
    (row,) = c.last.outputs
    assert one.index == 0 and obj.metrics is None and c.last.prompt_token_ids == [1, 2, 3, 4]
    if one.delta.role is not None:
        assert frame.f_lineno == 623 and one.delta.role == "assistant"
        assert one.delta.content == "" and one.finish_reason is None
        tag, count = "role", 0
    else:
        assert frame.f_lineno == 859 and local["output"] is row and one.delta.content == row.text
        if one.finish_reason is not None:
            assert one.finish_reason == "stop" and one.delta.content == " группа"
            tag, count = "content2+finish", 5
        else:
            assert one.delta.content == "Первая"
            tag, count = "content1", 2
    assert row.token_ids == ([21, 22, 23] if count == 5 else [11, 12])
    # Check the earlier observation too. A missing final field alone does not
    # tell us whether the input ever carried the detailed accumulator.
    if c.mode in ("first_only", "empty_tail"):
        assert c.spec is not None and c.spec.to_dict() == DETAIL
    carries_spec = count != 5 if c.mode == "first_only" else count == 5
    assert row.spec_decode_metrics is (c.spec if carries_spec else None)
    assert local["previous_num_tokens"] == [count]
    assert totals(s, obj.usage) == ((4, count, 4 + count) if c.continuous else None)
    return tag


def check_frame(item, data, expected):
    assert item == "data: " + data + "\n\n" and "\n" not in data and "\r" not in data
    body = json.loads(data, object_pairs_hook=reader.wire._unique_fields)
    assert render(body) == render(expected)
    return body


def fault_type(c, base):
    class Fault(base):
        def model_dump_json(self, *args, **kwargs):
            if not self.choices:
                assert self.metrics.speculative_decoding == DETAIL
                assert kwargs == {"exclude_unset": True, "exclude_none": True}
                assert examine(c, self) == "usage"
                c.events.append("failed_usage_dump")
                raise c.failure
            return super().model_dump_json(*args, **kwargs)

    return Fault


def expected_events(c, wrapped):
    events = ["group1", "role", "content1"]
    if c.mode != "fault":
        events += ["group2", "content2+finish"]
    if c.mode in ("fault", "after_stop"):
        events += ["source_error", "error"]
    elif c.mode != "close_finish":
        if c.mode == "empty_tail":
            events.append("empty_tail")
        events.append("source_end")
        if c.include:
            events.append("build")
            if c.mode == "dump":
                events += ["failed_usage_dump", "serialization_error_response"]
            else:
                events.append("usage")
        if c.mode not in ("close_usage", "dump"):
            events.append("metadata")
    if c.mode.startswith("close_"):
        return events + ["closed"]
    if wrapped:
        events.append("DONE")
    return events + ["exhausted"]


async def drive(s, wrapped, include, mode, level):
    before = asyncio.all_tasks()
    c = s.Case(s, include, mode, level)
    original = s.ChatCompletionStreamResponse
    if mode == "dump":
        assert wrapped
        s.ChatCompletionStreamResponse = fault_type(c, original)
    s.build_spec_decoding_metrics = c.build
    s.create_error_response = c.error_factory
    g = (c.chat_completion_stream_generator if wrapped else c.chat_completion_stream_generator_raw)(
        *c.args
    )
    records, serialized, frames = [], [], []
    closing = mode.startswith("close_")
    completed = not closing and c.failure is None
    try:
        async for item in g:
            assert len(records) < 6
            if wrapped:
                frames.append(item)
            if wrapped and item == DONE:
                assert g.ag_frame.f_lineno == 505 and c.source.ag_frame is None
                assert (c.raw.ag_frame is None) == (mode != "dump")
                tag = "DONE"
                assert totals(s, c.meta.final_usage_info) == (TOTALS if completed else None)
            elif wrapped and g.ag_frame.f_lineno == 504:
                assert mode == "dump" and c.error_seen and c.meta.final_usage_info is None
                assert c.raw.ag_frame.f_lineno == 919 and c.source.ag_frame is None
                serialized.append(check_frame(item, g.ag_frame.f_locals["data"], ERROR))
                tag = "serialization_error_response"
            else:
                obj = g.ag_frame.f_locals["chunk"] if wrapped else item
                tag = examine(c, obj)
                assert c.meta.final_usage_info is None
                assert (c.source.ag_frame is None) == (tag in ("usage", "error"))
                if wrapped:
                    assert g.ag_frame.f_lineno == 500
                    opts = (
                        {}
                        if tag == "error"
                        else {"exclude_unset": True, "exclude_none": tag == "usage"}
                    )
                    body = check_frame(
                        item, g.ag_frame.f_locals["data"], obj.model_dump(mode="json", **opts)
                    )
                    if tag == "usage":
                        assert body["choices"] == [] and "metrics" not in body["usage"]
                        assert body.get("metrics", {}).get("speculative_decoding") == c.expected
                    else:
                        assert "metrics" not in body
                    serialized.append(body)
            c.events.append(tag)
            records.append([tag, totals(s, c.meta.final_usage_info)])
            if (mode == "close_finish" and tag == "content2+finish") or (
                mode == "close_usage" and tag == "usage"
            ):
                await g.aclose()
                c.events.append("closed")
                break
        else:
            c.events.append("exhausted")
        assert g.ag_frame is None
        raw_open = c.raw.ag_frame is not None
        source_open = c.source.ag_frame is not None
        assert raw_open == (wrapped and (closing or mode == "dump"))
        assert source_open == (mode == "close_finish")
        assert c.events == expected_events(c, wrapped)
        assert c.calls == ([c.expected] if "build" in c.events else [])
        assert c.error_seen == (c.failure is not None)
        assert totals(s, c.meta.final_usage_info) == (TOTALS if completed else None)
        report = {
            "events": list(c.events),
            "visible": records,
            "meta": totals(s, c.meta.final_usage_info),
            "groups": sum(e in ("group1", "group2") for e in c.events),
            "raw_suspended": raw_open,
            "source_suspended": source_open,
            "build_returns": c.calls,
            "serialized": serialized,
        }
    finally:
        try:
            await g.aclose()
            if c.raw is not None:
                await c.raw.aclose()
            await c.source.aclose()
        finally:
            s.ChatCompletionStreamResponse = original
            s.build_spec_decoding_metrics = s.original_spec
            del s.create_error_response
    assert c.raw.ag_frame is c.source.ag_frame is g.ag_frame is None
    assert report["events"] == c.events and asyncio.all_tasks() == before
    return report, frames


def inspect(sse, frames, expected):
    # Feed the exact generator strings, including errors and incomplete endings.
    # Status 200 is a fixture input, never a response from an HTTP server.
    capture = reader.inspect_capture("".join(frames).encode(), stream=True, http_status=200)
    assert capture["state"] == expected
    if expected == "detailed":
        assert capture["per_step_accepted"] == [1, 2] and capture["per_step_drafted"] == [5, 5]
    if expected not in ("invalid", "no_usage"):
        assert capture["completion_tokens"] == 5
    return {
        "frames": frames,
        "events": sse["events"],
        "metadata": sse["meta"],
        "capture": capture,
        "usage_counts": [
            body["usage"]["completion_tokens"]
            for body in sse["serialized"]
            if body.get("usage") is not None
        ],
    }


def render(report):
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


async def suite(s, original_only):
    original, captures = {}, {}
    cases = [
        (
            include,
            mode,
            "detailed",
            "invalid" if mode != "full" else ("detailed" if include else "no_usage"),
        )
        for include in (False, True)
        for mode in ("full", "close_finish", "fault")
    ]
    cases += [
        (True, "close_usage", "detailed", "invalid"),
        (True, "full", "summary", "summary"),
        (True, "full", "none", "missing"),
    ]
    extras = [
        (True, "after_stop", "detailed", "invalid"),
        (True, "first_only", "detailed", "missing"),
        (True, "empty_tail", "detailed", "missing"),
        (True, "full", "no_steps", "no_steps"),
        (True, "continuous", "detailed", "detailed"),
        (False, "continuous", "detailed", "no_usage"),
        (False, "force", "detailed", "detailed"),
    ]
    async with asyncio.timeout(8):
        for include, mode, level, state in cases + ([] if original_only else extras):
            raw, _ = await drive(s, False, include, mode, level)
            sse, frames = await drive(s, True, include, mode, level)
            assert raw["events"] == [e for e in sse["events"] if e != "DONE"]
            assert raw["visible"] == [v for v in sse["visible"] if v[0] != "DONE"]
            assert raw["meta"] == sse["meta"] and raw["build_returns"] == sse["build_returns"]
            name = f"{mode}_{'on' if include else 'off'}_{level}"
            if (include, mode, level, state) in cases:
                original[name] = {"raw": raw, "sse": sse}
            captures[name] = inspect(sse, frames, state)
        failed, frames = await drive(s, True, True, "dump", "detailed")
        captures["serialization_control"] = inspect(failed, frames, "invalid")
        original["serialization_control"] = {
            "events": failed["events"][:-1],
            "usage_built": True,
            "usage_serialized": False,
            "meta": failed["meta"],
        }
    assert sha256(render(original).encode()).hexdigest() == ORIGINAL_SHA
    if original_only:
        return original
    return {"original": original, "captures": captures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source_root", type=Path, help="Snapshot directory containing api, defaults and extraApi"
    )
    parser.add_argument(
        "--original", action="store_true", help="Reproduce the nine pairs and serialization control"
    )
    args = parser.parse_args()
    report = asyncio.run(suite(snapshot(args.source_root), args.original))
    sys.stdout.buffer.write(render(report).encode())


if __name__ == "__main__":
    main()
