"""STEPVISIBLE1. Compare generator input, SSE fields and the benchmark's progress signal."""

import argparse
import asyncio
import json
import sys
import threading
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_vllm_residual as bench

if not __debug__:
    raise RuntimeError("Run with assertions enabled")

BENCH_SHA = "cb85e0e2f6dbb5805a5920ba1277d42c41ad1c9ecc879030abd026438da5e8a0"
ORIGINAL_SHA = "415b76a6370b04805f62ea150cfadf8e08efe7e598c72a36fb5ee3ea2a6426ee"
RID = "0123456789abcdef0123456789abcdef"
PROMPT = (301, 302, 303, 304)
BASE = (("", ()), ("", (11, 12)), (" ", (13,)), ("Слово", (14, 15, 16)), ("", (17,)))
# Input, expected first and subsequent accepted SSE ordinals, completion tokens.
ORIGINAL = {
    "base": (BASE, [4], 7),
    "no_prefill": (BASE[1:], [4], 7),
    "zero_id_finish": (BASE[:-1] + (("", ()),), [4], 6),
    "later_space": (BASE[:-1] + ((" ", (18,)), BASE[-1]), [4, 5], 8),
    "no_text": (BASE[:3] + BASE[-1:], [], 4),
}
EXTRA = {
    "empty_after_ids": (BASE[:2] + (("", ()),) + BASE[2:], [5], 7),
    "empty_stop": ((("", ()),), [], 0),
    "nbsp": (BASE[:2] + (("\u00a0", (13,)),) + BASE[3:], [4], 7),
    "zero_width": (BASE[:2] + (("\u200b", (13,)),) + BASE[3:], [3, 4], 7),
    "zero_width_only": ((("\u200b", (11,)),), [2], 1),
}
DONE = "data: [DONE]\n\n"


def token_list(ids):
    assert isinstance(ids, list) and all(type(i) is int for i in ids)
    return ids


def plain(choice, request):
    # No parser or tools. A zero-token STOP may have no content field at all.
    assert request.n == 1 and choice.index == 0
    assert choice.delta.content is None or isinstance(choice.delta.content, str)
    return choice


async def generate(api, groups, show):
    """Observe the unchanged r43 generators. Keep the ordinal on the producing side."""
    import replay_r43_stepstream as stream

    taken = []

    class Trial(api.Case):
        async def packets(self):
            for i, (text, ids) in enumerate(groups, 1):
                row = NS(
                    index=0,
                    text=text,
                    token_ids=list(ids),
                    finish_reason="stop" if i == len(groups) else None,
                    stop_reason=None,
                    spec_decode_metrics=None,
                )
                res = NS(
                    outputs=[row],
                    prompt_token_ids=list(PROMPT),
                    encoder_prompt_token_ids=None,
                    num_cached_tokens=0,
                    num_cache_creation_tokens=0,
                    metrics=None,
                )
                taken.append(res)
                yield res

    c = Trial(api, True, "full", "none")
    c.req.return_token_ids = show
    outer = c.chat_completion_stream_generator(
        c.req, c.source, "chatcmpl-" + RID, "synthetic", [], None, c.meta
    )
    frames, owners = [], []
    total = sum(len(ids) for _, ids in groups)
    try:
        async for line in outer:
            assert len(frames) < len(groups) + 4
            group = None
            if line == DONE:
                assert (
                    outer.ag_frame.f_lineno == 505 and c.raw.ag_frame is c.source.ag_frame is None
                )
                assert stream.totals(api, c.meta.final_usage_info) == (4, total, 4 + total)
            else:
                assert outer.ag_frame.f_lineno == 500 and c.meta.final_usage_info is None
                chunk = outer.ag_frame.f_locals["chunk"]
                assert isinstance(chunk, api.ChatCompletionStreamResponse)
                stream.check_frame(
                    line,
                    outer.ag_frame.f_locals["data"],
                    chunk.model_dump(
                        mode="json", exclude_unset=True, exclude_none=not chunk.choices
                    ),
                )
                frame = c.raw.ag_frame
                local = frame.f_locals
                assert local["last_res"] is taken[-1]
                if chunk.choices:
                    assert local["res"] is taken[-1] and c.source.ag_frame is not None
                    group = len(taken)
                    role = chunk.choices[0].delta.role is not None
                    assert frame.f_lineno == (623 if role else 859)
                    if not role:
                        assert local["output"] is taken[-1].outputs[0]
                    counted = 0 if role else sum(len(ids) for _, ids in groups[:group])
                    assert local["previous_num_tokens"] == [counted]
                else:
                    assert frame.f_lineno == 919 and c.source.ag_frame is None
                    assert local["previous_num_tokens"] == [total]
            frames.append(line)
            owners.append(group)
        assert outer.ag_frame is c.raw.ag_frame is c.source.ag_frame is None
        assert len(taken) == len(groups)
        for res, (text, ids) in zip(taken, groups, strict=True):
            (row,) = res.outputs
            assert (
                row.text == text
                and row.token_ids == list(ids)
                and res.prompt_token_ids == list(PROMPT)
            )
    finally:
        await outer.aclose()
        if c.raw is not None:
            await c.raw.aclose()
        await c.source.aclose()
    return frames, owners


def measured_read(frames):
    """Bind the real reader's list.append and Event.set to offsets, never to elapsed times."""
    data = "".join(frames).encode()
    offsets = {}
    position = 0
    for ordinal, frame in enumerate(frames, 1):
        position += len(frame.encode())
        offsets[position] = ordinal
    payloads = []
    with BytesIO(data) as buf:
        parser = bench._events(buf, float("inf"))
        try:
            for ordinal, frame in enumerate(frames, 1):
                payload, _ = next(parser)
                assert (
                    frame.encode() == b"data: " + payload + b"\n\n"
                    and offsets[buf.tell()] == ordinal
                )
                payloads.append(payload)
        finally:
            parser.close()
    assert payloads[-1] == b"[DONE]" and b"[DONE]" not in payloads[:-1]
    first = {}

    class Result(dict):
        def __setitem__(self, key, value):
            if key in ("reasoning_first_ns", "content_first_ns"):
                channel = key.removesuffix("_first_ns")
                assert channel not in first and event.is_set() and value == stamps[-1]
                first[channel] = offsets[buf.tell()]
            super().__setitem__(key, value)

    result = Result(
        {
            "request_id": RID,
            "request_id_mode": "json_sse",
            "finish_reason": None,
            "completion_tokens": None,
            "prompt_tokens": None,
            "reasoning_chunks": 0,
            "content_chunks": 0,
            "reasoning_first_ns": None,
            "content_first_ns": None,
            "done_ns": None,
        }
    )
    actions = []
    with BytesIO(data) as buf:

        class Signal(threading.Event):
            def set(self):
                assert not self.is_set() and len(stamps) == 1
                assert result["content_first_ns"] is result["reasoning_first_ns"] is None
                super().set()
                actions.append(["set", offsets[buf.tell()]])

        class Stamps(list):
            def append(self, stamp):
                assert event.is_set() == bool(self)
                super().append(stamp)
                actions.append(["append", offsets[buf.tell()]])

        event, stamps = Signal(), Stamps()
        status = "ok"
        try:
            bench._consume(buf, float("inf"), result, stamps, 64, event)
        except bench._Failure as exc:
            status = str(exc)
        last = offsets[buf.tell()]
    accepted = [i for action, i in actions if action == "append"]
    assert event.is_set() == bool(accepted)
    if accepted:
        assert actions[:2] == [["append", accepted[0]], ["set", accepted[0]]]
        assert stamps[0] in (result["reasoning_first_ns"], result["content_first_ns"])
    assert (result["done_ns"] is not None) == (last == len(frames))
    return (
        payloads,
        result,
        {
            "actions": actions,
            "first_sse": first,
            "status": status,
            "read_through": last,
            "content_chunks": result["content_chunks"],
            "reasoning_chunks": result["reasoning_chunks"],
        },
    )


def inspect(frames, owners, groups, show, accepted, total):
    payloads, result, observation = measured_read(frames)
    wires = [json.loads(p, object_pairs_hook=bench._unique_fields) for p in payloads[:-1]]
    emitted, count = [1], 0  # Initial role, then any non-prefill chunks.
    for index, (text, tokens) in enumerate(groups, 1):
        count += len(tokens)
        if text or count or index == len(groups):
            emitted.append(index)
    assert owners == emitted + [None, None]
    assert len(owners) == len(frames) and observation["read_through"] == len(frames)
    assert observation["status"] == ("ok" if accepted else "no_output")
    assert result["finish_reason"] == "stop" and not result["reasoning_chunks"]
    signals = [i for action, i in observation["actions"] if action == "set"]
    assert observation["first_sse"] == ({"content": accepted[0]} if accepted else {})
    assert signals == accepted[:1] and result["content_chunks"] == len(accepted)
    assert [i for action, i in observation["actions"] if action == "append"] == accepted
    assert result["prompt_tokens"] == len(PROMPT) and result["completion_tokens"] == total
    ids, trace = [], []
    for i, obj in enumerate(wires, 1):
        group = owners[i - 1]
        assert obj["id"] == "chatcmpl-" + RID and obj["object"] == "chat.completion.chunk"
        assert ("prompt_token_ids" in obj) == (i == 1)
        if i == 1:
            prompt = obj["prompt_token_ids"]
            assert prompt == (list(PROMPT) if show else None)
        if group is None:
            assert i == len(wires) and obj["choices"] == []
            assert obj["usage"] == {
                "prompt_tokens": 4,
                "completion_tokens": total,
                "total_tokens": 4 + total,
            }
            trace.append([i, None, "usage", None])
            continue
        (choice,) = obj["choices"]
        assert choice["index"] == 0 and obj.get("usage") is None
        delta = choice["delta"]
        visible = choice.get("token_ids")
        if i == 1:
            assert (
                delta == {"role": "assistant", "content": ""}
                and visible is None
                and choice["finish_reason"] is None
            )
            tag = "role"
        else:
            text, tokens = groups[group - 1]
            assert delta == ({"content": text} if text or total else {})
            assert visible == (list(tokens) if show else None)
            ids.extend(visible or [])
            assert choice["finish_reason"] == ("stop" if group == len(groups) else None)
            tag = "empty" if not text else "text" if text.strip() else "space"
            if choice["finish_reason"] is not None:
                tag += "+finish"
        trace.append([i, group, tag, visible])
    trace.append([len(frames), None, "DONE", None])
    all_ids = [i for _, tokens in groups for i in tokens]
    assert len(all_ids) == total and ids == (all_ids if show else [])
    return {
        "trace": trace,
        "signal_sse": signals,
        "accepted_sse": accepted,
        "status": observation["status"],
        "prompt_ids": prompt,
        "output_ids": ids,
        "completion_tokens": total,
    }, observation


def reader_cases(base):
    """Client-only controls. These edits are not observations of model behaviour."""
    cases = {}
    for name, delta, expected in [
        ("reasoning", {"reasoning": "A"}, [3, 4]),
        ("alias", {"reasoning_content": "A"}, [3, 4]),
        ("both", {"reasoning": " ", "reasoning_content": "A"}, [4]),
    ]:
        frames = base.copy()
        obj = json.loads(frames[2][6:-2])
        obj["choices"][0]["delta"] = delta
        frames[2] = "data: " + json.dumps(obj) + "\n\n"
        _, result, observed = measured_read(frames)
        assert observed["status"] == "ok" and result["content_chunks"] == 1
        assert result["reasoning_chunks"] == len(expected) - 1
        assert observed["first_sse"] == (
            {"reasoning": 3, "content": 4} if len(expected) == 2 else {"content": 4}
        )
        assert [i for op, i in observed["actions"] if op == "append"] == expected
        cases[name] = {"frames": frames, "reader": observed}
    frames = base[:4] + ['data: {"error":{"message":"fixture"}}\n\n', DONE]
    _, result, observed = measured_read(frames)
    assert observed["status"] == "api_error" and observed["read_through"] == 5
    assert observed["actions"] == [["append", 4], ["set", 4]]
    assert result["completion_tokens"] is result["done_ns"] is None
    cases["error_after_signal"] = {"frames": frames, "reader": observed}
    return cases


def render(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


async def suite(root, original_only):
    import replay_r43_stepstream as stream

    assert sha256(Path(bench.__file__).read_bytes()).hexdigest() == BENCH_SHA
    # The original digest distinguishes the "text" tag, not the actual string.
    assert BASE[3] == ("Слово", (14, 15, 16))
    api = stream.snapshot(root)
    api.as_list = token_list
    api.maybe_filter_parallel_tool_calls = plain
    original, additional, captures = {}, {}, {}
    async with asyncio.timeout(5):
        for name, (groups, accepted, total) in (
            ORIGINAL if original_only else ORIGINAL | EXTRA
        ).items():
            pair, capture = {}, {}
            for show in (False, True):
                key = "on" if show else "off"
                frames, owners = await generate(api, groups, show)
                pair[key], observed = inspect(frames, owners, groups, show, accepted, total)
                capture[key] = {"frames": frames, "groups": owners, "reader": observed}
            assert capture["on"]["reader"] == capture["off"]["reader"]
            assert [v[:3] for v in pair["off"]["trace"]] == [v[:3] for v in pair["on"]["trace"]]
            captures[name] = capture
            (original if name in ORIGINAL else additional)[name] = pair
    assert sha256(render(original)).hexdigest() == ORIGINAL_SHA
    if original_only:
        return original
    return {
        "original": original,
        "additional": additional,
        "captures": captures,
        "reader_only": reader_cases(captures["base"]["off"]["frames"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source_root", type=Path, help="Directory containing api, defaults and extraApi"
    )
    parser.add_argument("--original", action="store_true", help="Reproduce the original five pairs")
    args = parser.parse_args()
    sys.stdout.buffer.write(render(asyncio.run(suite(args.source_root, args.original))))


if __name__ == "__main__":
    main()
