"""STEPSINGLE1. Replay client streams and isolated fleet checks without HTTP or workers."""

import argparse
import ast
import json
import sys
import threading
from concurrent.futures import Future
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
from itertools import count
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_stream_summary import BATCH_SIZES, summarize

if not __debug__:
    raise RuntimeError("Run with assertions enabled")

TOOLS = Path(__file__).resolve().parent
CLIENT = "cb85e0e2f6dbb5805a5920ba1277d42c41ad1c9ecc879030abd026438da5e8a0"
WINDOW = "bef8fac04af0de472bc1e3bd27160554913a3b7d00da20a1109c3c387e463296"
VISIBLE = "cd5b3fe6015ccc081d99f81e8b6c1875d60015e97117b2ee66b995e6cb2b1796"
ORIGINAL = "692af5d7c14b84af5398964ecbcee604035824a80e18b71e6cc7675d217b42af"
SAMPLES = {
    "one_token": (["A"], 1),
    "one_fragment": (["AB "], 3),
    "two_fragments": (["A", "B "], 3),
    "trailing_space": (["AB", " "], 3),
    "tied_marks": (["A", "B "], 3),
    "missing_usage": (["A", "B "], None),
}
EXTRA = {"split_one_token": (["A", "B "], 1), "leading_space": ([" ", "AB"], 3)}


def checked(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"source mismatch: {path.name}")
    return raw


def functions():
    # Keep module replacements local to this replay. No CLI is invoked.
    path = TOOLS / "bench_vllm_residual.py"
    client = {"__name__": "isolated_client", "__file__": str(path)}
    exec(compile(checked(path, CLIENT), str(path), "exec", dont_inherit=True), client)  # noqa: S102 - digest pinned above
    path = TOOLS / "bench_fleet_window.py"
    tree = ast.parse(checked(path, WINDOW), filename=str(path))

    def select(parent, name):
        (node,) = [n for n in parent.body if isinstance(n, ast.FunctionDef) and n.name == name]
        return node

    window = select(tree, "run_window")
    calls = sorted(
        (n.lineno, *(arg.value for arg in n.args))
        for n in ast.walk(window)
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "stream"
    )
    assert [(index, size) for _, index, size in calls] == list(enumerate(BATCH_SIZES))
    # Compile entire definitions. Never execute run_window, imports or setup.
    body = [select(tree, "require"), select(window, "save"), select(window, "stream")]
    return client, compile(
        ast.Module(body=body, type_ignores=[]), str(path), "exec", dont_inherit=True
    )


def wire(name, key):
    if name == "visible_base":
        path = TOOLS.parent / "reports/r43-stepvisible-20261219.json"
        frames = json.loads(checked(path, VISIBLE))["captures"]["base"]["off"]["frames"]
        return "".join(frames).encode()
    parts, tokens = (SAMPLES | EXTRA)[name]

    def delta(text, **fields):
        return {"index": 0, "delta": {"content": text, **fields}, "finish_reason": None}

    objects = [{"choices": [delta("", role="assistant")]}]
    objects.extend({"choices": [delta(part)]} for part in parts)
    objects.append({"choices": [{**delta(""), "finish_reason": "stop"}]})
    if tokens is not None:
        objects.append(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 5,
                    "completion_tokens": tokens,
                    "total_tokens": 5 + tokens,
                },
            }
        )
    return (
        b"".join(
            b"data: " + json.dumps({"id": "chatcmpl-" + key, **obj}).encode() + b"\n\n"
            for obj in objects
        )
        + b"data: [DONE]\n\n"
    )


def read(client, name, key, event, http, tick):
    raw = wire(name, key)
    calls = []

    def memory_exchange(
        endpoint, api_key, body, deadline, result, stamps, max_tokens, wait_eof, signal
    ):
        assert api_key is None and not calls and wait_eof and signal is event
        payload = json.loads(body)
        assert payload["request_id"] == key and payload["stream_options"] == {"include_usage": True}
        assert result["request_id_mode"] == "json_sse"
        calls.append(key)
        if http:
            result["http_status"] = 200  # Fixture field only, no HTTP exchange.
        with BytesIO(raw) as stream:
            try:
                client["_consume"](stream, deadline, result, stamps, max_tokens, signal)
            finally:
                assert stream.tell() == len(raw)

    start = tick()

    def ordinal():
        value = tick()
        return min(value, start + 2) if name == "tied_marks" else value

    client.update(_exchange=memory_exchange, time=SimpleNamespace(perf_counter_ns=ordinal))
    row = client["run_once"](
        "http://localhost",
        "fixture",
        max_tokens=8,
        request_id=key,
        request_id_mode="json_sse",
        first_token_event=event,
    )
    assert calls == [key] and (event is None or event.is_set())
    assert row["finish_reason"] == "stop" and row["done_ns"] is not None
    assert row["completion_tokens"] == (7 if name == "visible_base" else (SAMPLES | EXTRA)[name][1])
    assert row["request_id_confirmed"] is row["ok"] and not row["reasoning_chunks"]
    return row


class MemoryRoot:
    """Destination for the original save(). Each write is a JSON round trip."""

    def __init__(self):
        self.saved = []

    def __truediv__(self, filename):
        assert filename == "result.json"
        return self

    def write_text(self, data, *, encoding):
        assert encoding == "ascii"
        self.saved.append(json.loads(data))


def immediate(max_workers):
    assert max_workers == 1

    def submit(callback):
        future = Future()
        future.set_result(callback())
        return future

    return nullcontext(SimpleNamespace(submit=submit))


def trial(sources, names, *, size=1, http=True, duplicate=False, signal=True):
    """Run isolated baseline stream calls through the position under test."""
    client, code = sources
    clock = count(1).__next__
    root = MemoryRoot()
    target = 0 if size == 1 else 3
    assert size == BATCH_SIZES[target]
    report = {"calls": [], "finished": False}
    steps = []

    def request(index, events):
        rows = []
        for slot, name in enumerate(names if index == target else ["two_fragments"]):
            key = f"{1 + index * 2 + (0 if duplicate else slot):032x}"
            if name == "visible_base":
                key = "0123456789abcdef0123456789abcdef"
            event = events[slot] if index != target or signal else None
            rows.append(read(client, name, key, event, index != target or http, clock))
        return rows

    def binding(calls):
        assert calls == root.saved[-1]["calls"]
        outcome = client["request_binding"](calls)
        steps.append(outcome)
        return outcome

    def drain(n):
        steps.append("drain")
        return 3

    scope = {
        "root": root,
        "report": report,
        "json": json,
        "threading": threading,
        "time": SimpleNamespace(perf_counter_ns=clock, sleep=lambda _: None),
        "ThreadPoolExecutor": immediate,
        "gate": None,
        "workers": {},
        "first_token_events": True,
        "snapshot": lambda: None,
        "request": request,
        "request_binding": binding,
        "drain": drain,
    }
    exec(code, scope)  # noqa: S102 - three full definitions from pinned source
    for i in range(target):
        scope["stream"](i, BATCH_SIZES[i])
    steps.clear()
    outcome = "reached simulated drain"
    try:
        scope["stream"](target, size)
    except RuntimeError as err:
        assert str(err) in (
            "stream failed",
            "invalid request ID binding",
            "missing first token event",
        )
        outcome = str(err)
    assert len(root.saved) == target + 1 and root.saved[-1] == report and not report["finished"]
    assert bool(steps) == (outcome != "stream failed")
    assert ("drain" in steps) == (outcome == "reached simulated drain")
    saved = root.saved[-1]
    prefix = summarize(saved)
    by_call = prefix.pop("by_call")
    result = {
        "target_call": by_call[target],
        "stream_check": "pass" if steps else "stream failed",
        "binding_checked": steps[0] if steps else None,
        "offline_binding": client["request_binding"](saved["calls"]),
        "outcome": outcome,
        "saved_prefix": prefix,
    }
    return result, saved


def render(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def suite(original_only=False):
    sources = functions()
    samples, groups, extended = {}, {}, {}
    for name, (parts, _) in SAMPLES.items():
        check, report = trial(sources, [name], http=False)
        (row,) = report["calls"][0]["batch"]
        samples[name] = {
            "content": parts,
            "completion_tokens": row["completion_tokens"],
            "accepted_chunks": row["chunks"],
            "ok": row["ok"],
            "error": row["error"],
            "ttft_present": row["ttft_ms"] is not None,
            "itl_est_present": row["itl_est_ms"] is not None,
            "last_after_first": row["last_ns"] > row["first_ns"],
            "gate": check["stream_check"],
        }
        extended[name + "_no_http"] = check
    for names in (
        ["two_fragments", "trailing_space"],
        ["two_fragments", "one_fragment"],
        ["two_fragments"],
    ):
        check, _ = trial(sources, names, size=2, http=False)
        groups["+".join(names)] = {"count": 2, "gate": check["stream_check"]}
    original = {"samples": samples, "batch_controls": groups}
    assert sha256(render(original)).hexdigest() == ORIGINAL
    if original_only:
        return original
    for name in [*SAMPLES, *EXTRA, "visible_base"]:
        extended[name], _ = trial(sources, [name])
    pair = ["two_fragments", "trailing_space"]
    for key, names, kwargs in [
        ("pair", pair, {"size": 2}),
        ("mixed", ["two_fragments", "one_fragment"], {"size": 2}),
        ("short_batch", ["two_fragments"], {"size": 2}),
        ("repeated_id", pair, {"size": 2, "duplicate": True}),
        ("missing_signal", ["two_fragments"], {"signal": False}),
    ]:
        extended[key], _ = trial(sources, names, **kwargs)
    return {"original": original, "diagnostics": extended}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--original", action="store_true", help="Print only the six cases and three group checks"
    )
    args = parser.parse_args()
    sys.stdout.buffer.write(render(suite(args.original)))


if __name__ == "__main__":
    main()
