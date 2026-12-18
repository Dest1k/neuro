"""STEPYIELD1. Local r43 producer/consumer hand-off with a synthetic core."""

import argparse
import asyncio
import json
import sys
from collections import deque
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_stepkey as sk

EXT, KEY = "local", "local-1234abcd"
Packet = sk.RequestOutput
assert not hasattr(Packet, "add")
MARKER = Packet(finished=True)


class EngineDeadError(Exception):
    pass


class EngineGenerateError(Exception):
    pass


class AbortFailure(RuntimeError):
    """Raised only by the synthetic receiver of the selected list."""


def bind(owner, taps):
    # Each trial gets a fresh set of r43 classes, methods and module globals.
    scope = sk.make_scope(deque(["1234abcd" + "0" * 24]), False, owner.handler_errors)
    owner.collector = scope["RequestOutputCollector"]
    owner.reason = scope["FinishReason"]
    scope["envs"].VLLM_V1_OUTPUT_PROC_CHUNK_SIZE = 8
    scope["logger"].exception = owner.record_error
    scope.update(
        STREAM_FINISHED=MARKER,
        LogprobsProcessor=NS(
            from_new_request=lambda **kw: NS(
                logprobs=None,
                cumulative_logprob=None,
                update_from_output=lambda row: None,
                pop_prompt_logprobs=lambda: None,
                pop_prompt_token_id_logprobs=lambda: None,
            )
        ),
        EngineDeadError=EngineDeadError,
        EngineGenerateError=EngineGenerateError,
        AsyncGenerator=AsyncGenerator,
        PoolingParams=type("PoolingParams", (), {}),
        EngineCoreRequest=type("EngineCoreRequest", (), {}),
        extract_prompt_components=lambda model, prompt: (None, None, None),
    )
    for name in ("VLLMClientError", "GracefulHTTPError", "GenerationError"):
        scope[name] = type(name, (Exception,), {})
    for name in ("generate", "add_request", "_add_request", "_run_output_handler"):
        setattr(owner, name, scope[name].__get__(owner))
    owner.original_abort = scope["abort"].__get__(owner)
    if taps:
        scope["RequestOutputCollector"] = observed(owner)
    return scope


def label(obj):
    if obj is MARKER:
        return "STREAM_FINISHED"
    if obj is None or isinstance(obj, BaseException):
        return None if obj is None else type(obj).__name__
    assert isinstance(obj, Packet) and obj.request_id == EXT and obj.prompt_token_ids == [7]
    (one,) = obj.outputs
    return (one.finish_reason, tuple(one.token_ids), obj.finished)


def observed(owner):
    class Observed(owner.collector):
        def put(self, obj):
            old = self.output
            super().put(obj)
            assert self.output is obj and self.ready.is_set()
            owner.log.append(("put", label(obj), "previous", label(old)))
            owner.puts.append(obj)

        def get_nowait(self):
            try:
                result = super().get_nowait()
            except BaseException as e:
                owner.log.append(("nowait_raise", label(e)))
                raise
            assert self.output is None and not self.ready.is_set()
            if result is not None:
                assert owner.puts[-1] is result
            owner.log.append(("nowait", label(result)))
            return result

        async def get(self):
            assert self.output is None
            owner.log.append(("wait",))
            try:
                result = await super().get()
            except BaseException as e:
                owner.log.append(("wait_raise", label(e)))
                raise
            assert self.output is None and not self.ready.is_set() and owner.puts[-1] is result
            owner.log.append(("wait_return", label(result)))
            return result

        def close(self):
            super().close()
            owner.log.append(("close", label(self.output), self.ready.is_set()))

    return Observed


class Trial:
    abort_keys = (KEY,)
    errored = log_stats = log_requests = False
    output_handler = logger_manager = model_config = None
    renderer = NS(mm_processor_cache=None)
    vllm_config = NS(cache_config=NS(kv_sharing_fast_prefill=False))

    def __init__(self, taps, fail):
        self.handler_errors = []
        self.failure = AbortFailure("synthetic transfer failure") if fail else None
        self.source_error = None
        self.saved_at_cancel = None
        r = self.scope = bind(self, taps)
        self.log, self.puts, self.aborts, self.sent = [], [], [], []
        self.q = None
        self.taps = taps
        self.feed, self.parked = asyncio.Queue(), asyncio.Event()
        self.input_processor = type("Input", (), {"assign_request_id": r["assign_request_id"]})()
        self.input_processor.process_inputs = lambda key, prompt, params, **kw: NS(
            request_id=key,
            external_req_id=None,
            prompt_token_ids=[7],
            prompt_embeds=None,
            lora_request=None,
            sampling_params=params,
            params=params,
            arrival_time=0,
            resumable=False,
        )
        self.output_processor = r["OutputProcessor"](None, log_stats=False)
        self.engine_core = NS(
            add_request_async=self.registered,
            get_output_async=self.source,
            abort_requests_async=self.sink,
        )
        self.gen = self.new_generator(EXT)

    def new_generator(self, external):
        params = NS(
            n=1,
            extra_args=None,
            detokenize=False,
            output_kind=self.scope["RequestOutputKind"].DELTA,
            stream_interval=None,
            max_tokens=5,
            top_p=1,
            temperature=0,
        )
        return self.generate({"type": "tokens"}, params, external)

    def record_error(self, message):
        self.handler_errors.append(sys.exception())
        self.log.append(("handler_error",))

    async def get_supported_tasks(self):
        return ("generate",)

    def check_admission(self, request_id):
        assert request_id == KEY

    async def registered(self, req):
        assert req.external_req_id == EXT and req.request_id == KEY
        self.q = self.output_processor.request_states[KEY].queue
        assert self.q.request_id == KEY and self.q._input_stream_task is None
        self.log.append(("registered", self.q.request_id))

    async def source(self):
        if self.feed.empty():
            self.parked.set()
        item = await self.feed.get()
        if isinstance(item, Exception):
            raise item
        return item

    def submit(self, ids, final=False, error=None, *, key=KEY):
        self.parked.clear()
        self.source_error = error
        row = NS(
            request_id=key,
            new_token_ids=list(ids),
            error=None,
            finished=final,
            finish_reason=self.reason.STOP if final else None,
            stop_reason=None,
            pooling_output=None,
            kv_transfer_params=None,
            ec_transfer_params=None,
            routed_experts=None,
            prefill_stats=None,
            spec_decode_metrics=None,
            new_sampling_mask=None,
        )
        self.feed.put_nowait(
            NS(outputs=[row], timestamp=0, weight_version=None, scheduler_stats=None)
        )
        if error is not None:
            self.feed.put_nowait(error)

    async def abort(self, key, internal=False):
        assert internal is True and key in self.abort_keys
        self.aborts.append((key, internal))
        self.log.append(("abort", key, internal))
        return await self.original_abort(key, internal=internal)

    async def sink(self, ids):
        assert type(ids) is list
        self.sent.append(list(ids))
        self.log.append(("sink", list(ids)))
        if self.failure is not None:
            raise self.failure


FIRST = (None, (11, 12), False)
FINAL = ("stop", (21, 22, 23), True)
UNREAD = (None, (21,), False)
ABORT = ("abort", (), True)
# mode -> (yield final, call abort, sink receives key, residual slot, handler exited)
CASES = {
    "exhaust_nowait": (1, 0, 0, None, 0),
    "exhaust_wait": (1, 0, 0, None, 0),
    "close_first": (0, 1, 1, ABORT, 0),
    "close_first_final_queued": (0, 1, 0, FINAL, 0),
    "close_final": (1, 1, 0, None, 0),
    "cancel_wait": (0, 1, 1, ABORT, 0),
    "cancel_ready": (0, 1, 0, FINAL, 0),
    "replace_nowait": (0, 1, 1, ABORT, 1),
    "replace_wait": (0, 1, 1, ABORT, 1),
    "dead_wait": (0, 0, 0, None, 1),
    "error_after_final": (1, 0, 0, None, 1),
    "marker_control": (0, 0, 0, None, 0),
}


async def waiting(c, readers):
    t = asyncio.create_task(anext(c.gen))
    readers.append(t)
    await asyncio.sleep(0)  # One turn, then verify actual suspension on this Event.
    assert not t.done() and not c.q.ready.is_set() and c.q.output is None
    chain = []
    coro = c.gen.ag_await
    while hasattr(coro, "cr_code"):
        chain.append(coro.cr_code)
        if coro.cr_code is asyncio.Event.wait.__code__:
            assert coro.cr_frame.f_locals["self"] is c.q.ready
        coro = coro.cr_await
    assert c.collector.get.__code__ in chain and asyncio.Event.wait.__code__ in chain
    assert coro is not None and not t.done()
    c.log.append(("confirmed_wait",))
    return t


def yielded(c, out, expected):
    assert label(out) == expected and c.q.output is None and not c.q.ready.is_set()
    if c.taps:
        assert c.puts[-1] is out
    assert c.gen.ag_frame is not None and c.gen.ag_frame.f_lineno == 802
    assert not c.gen.ag_running
    c.log.append(("yield", label(out)))


async def exhausted(c):
    try:
        await anext(c.gen)
    except StopAsyncIteration:
        c.log.append(("exhausted",))
    else:
        raise AssertionError("Expected StopAsyncIteration")


async def second(c, mode, readers):
    if mode == "marker_control":
        # Isolate the consumer's identity check. No streaming-input producer.
        p = c.output_processor
        p._finish_request(p.request_states[KEY])
        c.log.append(("inject_marker",))
        c.q.put(MARKER)
        await exhausted(c)
        return
    if mode == "close_first":
        await c.gen.aclose()
        return
    wait = mode.endswith("_wait") or mode == "cancel_ready"
    t = await waiting(c, readers) if wait else None
    if mode in ("cancel_wait", "cancel_ready"):
        if mode == "cancel_ready":
            # Handler wakes first, puts STOP and parks. Cancel before the reader resumes.
            c.submit(FINAL[1], True)

            def cancel():
                c.saved_at_cancel = c.q.output
                assert label(c.saved_at_cancel) == FINAL
                c.log.append(("cancel", label(c.q.output), t.cancel()))

            asyncio.get_running_loop().call_soon(cancel)
        else:
            c.log.append(("cancel", label(c.q.output), t.cancel()))
        try:
            await t
        except asyncio.CancelledError:
            assert t.cancelled() and not asyncio.current_task().cancelling()
            assert ("cancel", FINAL if mode == "cancel_ready" else None, True) in c.log
            c.log.append(("reader_cancelled",))
            return
        raise AssertionError("Missing cancellation")

    replace = mode.startswith("replace") or mode == "dead_wait"
    error = (
        EngineDeadError() if mode == "dead_wait" else RuntimeError() if CASES[mode][-1] else None
    )
    c.submit(UNREAD[1] if replace else FINAL[1], not replace, error)
    saved = None
    if not wait:
        if error is not None:
            await c.output_handler
        else:
            await c.parked.wait()
        saved = c.q.output
        assert c.q.ready.is_set()
        if replace:
            assert saved is error
        else:
            assert label(saved) == FINAL
        c.log.append(("unread", label(saved)))
    if mode == "close_first_final_queued":
        await c.gen.aclose()
        assert c.q.output is saved
        return
    if replace:
        try:
            await (t if wait else anext(c.gen))
        except (EngineGenerateError, EngineDeadError) as e:
            assert (
                e is error
                if mode == "dead_wait"
                else type(e) is EngineGenerateError and e.__cause__ is error
            )
            c.log.append(("raised", label(e)))
        else:
            raise AssertionError("Overwritten packet must not be yielded")
        return
    out = await (t if wait else anext(c.gen))
    if not wait:
        assert saved is out
    yielded(c, out, FINAL)
    assert not c.aborts and not c.sent and not c.output_processor.request_states
    if mode == "close_final":
        await c.gen.aclose()
    else:
        await exhausted(c)


def check_failure(c, mode, exc, readers):
    assert exc is c.failure and exc.__cause__ is None
    cause = exc.__context__
    if mode.startswith("cancel"):
        assert type(cause) is asyncio.CancelledError
        assert not readers[-1].cancelled() and readers[-1].exception() is exc
    elif mode.startswith("replace"):
        assert c.source_error is not None and cause is c.source_error
    else:
        assert mode.startswith("close") and type(cause) is GeneratorExit
    c.log.append(("transfer_error", label(exc), label(cause)))
    return label(cause)


def check_slot(c, mode, slot):
    assert label(c.q.output) == slot and c.q.ready.is_set() == (slot is not None)
    if mode == "cancel_ready":
        assert c.q.output is c.saved_at_cancel
    if c.taps and slot is not None:
        assert c.q.output is c.puts[-1]


def check_handler_error(c):
    if c.source_error is None:
        assert not c.handler_errors
    else:
        assert len(c.handler_errors) == 1 and c.handler_errors[0] is c.source_error


async def run(mode, taps, fail=False):
    before = asyncio.all_tasks()
    c, readers = Trial(taps, fail), []
    last, aborting, active, slot, ended = CASES[mode]
    try:
        t = await waiting(c, readers)
        c.submit(FIRST[1])
        yielded(c, await t, FIRST)
        assert c.output_processor.request_states[KEY].queue is c.q
        try:
            await second(c, mode, readers)
        except AbortFailure as exc:
            assert fail
            context = check_failure(c, mode, exc, readers)
        else:
            assert not fail
        if mode == "cancel_ready":
            assert ("cancel", FINAL, True) in c.log
        if mode == "cancel_wait":
            assert ("cancel", None, True) in c.log
        check_handler_error(c)
        assert c.gen.ag_frame is None
        assert all(t.done() for t in readers)
        assert c.aborts == ([(KEY, True)] if aborting else [])
        assert c.sent == ([[KEY]] if active else [[]] if aborting else [])
        check_slot(c, mode, slot)
        assert c.q._input_stream_task is None and c.feed.empty()
        p = c.output_processor
        assert list(p.request_states) == ([KEY] if mode == "dead_wait" else [])
        assert dict(p.external_req_ids) == ({EXT: [KEY]} if mode == "dead_wait" else {})
        yielded_rows = [e[1] for e in c.log if e[0] == "yield"]
        assert yielded_rows == ([FIRST, FINAL] if last else [FIRST])
        handler = c.output_handler
        assert handler.done() == bool(ended)
        assert c.log.count(("handler_error",)) == ended
        if ended:
            assert handler.result() is None
        else:
            assert c.parked.is_set()
        extra = asyncio.all_tasks() - before
        assert extra == (set() if ended else {handler})
        result = {
            "yielded": yielded_rows,
            "abort": c.aborts,
            "sink": c.sent,
            "slot": slot,
            "ready": c.q.ready.is_set(),
            "registered": list(p.request_states),
            "handler": "returned" if ended else "waiting",
            "extra_tasks": len(extra),
        }
        if fail:
            result.update(error="AbortFailure", context=context)
        if taps:
            assert [e for e in c.log if e[0] == "close"] == [("close", slot, slot is not None)]
            puts = [label(o) for o in c.puts]
            expected = [FIRST]
            if mode.startswith("replace") or mode == "dead_wait":
                expected += [UNREAD, "EngineDeadError" if mode == "dead_wait" else "RuntimeError"]
                assert ("put", expected[-1], "previous", UNREAD) in c.log
                assert (
                    "nowait_raise" if mode == "replace_nowait" else "wait_raise",
                    expected[-1],
                ) in c.log
            elif mode == "marker_control":
                expected += ["STREAM_FINISHED"]
                assert ("nowait", "STREAM_FINISHED") in c.log
            elif last or slot == FINAL:
                expected += [FINAL]
            if active:
                expected += [ABORT]
            assert puts == expected == [event[1] for event in c.log if event[0] == "put"]
            if last:
                assert ("wait_return" if mode == "exhaust_wait" else "nowait", FINAL) in c.log
            if mode.startswith("cancel"):
                assert ("wait_raise", "CancelledError") in c.log
        # A second close must not issue another abort or clear the retained slot.
        saved, len_log = c.q.output, len(c.log)
        await c.gen.aclose()
        assert len(c.log) == len_log and c.q.output is saved
    finally:
        for t in readers:
            if not t.done():
                t.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        await c.gen.aclose()
        if c.output_handler is not None:
            if not c.output_handler.done():
                c.output_handler.cancel()
            await asyncio.gather(c.output_handler, return_exceptions=True)
    assert asyncio.all_tasks() == before
    result["extra_after_fixture_cleanup"] = 0
    return result, c.log


async def pair(mode, fail):
    base, _ = await run(mode, False, fail)
    tapped, events = await run(mode, True, fail)
    assert base == tapped
    return dict(tapped, events=events)


def check_pair(mode, normal, failed):
    # The receiver raises after recording the call. The same local transitions
    # must occur through close, including any queued but unconsumed STOP.
    expected = normal["events"]
    if mode.startswith("cancel"):
        assert expected[-1][0] == "reader_cancelled"
        expected = expected[:-1]
    elif mode.startswith("replace"):
        assert expected[-1][0] == "raised"
        expected = expected[:-1]
    assert expected[-2][0] == "sink" and expected[-1][0] == "close"
    assert failed["events"] == [*expected, ("transfer_error", "AbortFailure", failed["context"])]
    assert {k: v for k, v in normal.items() if k != "events"} == {
        k: v for k, v in failed.items() if k not in {"events", "error", "context"}
    }


async def suite(original):
    ordinary = {}
    failures = {}
    async with asyncio.timeout(5):
        for mode, (_, abort, *_) in CASES.items():
            ordinary[mode] = await pair(mode, False)
            if abort and not original:
                failures[mode] = await pair(mode, True)
                check_pair(mode, ordinary[mode], failures[mode])
    if original:
        return ordinary
    return {"ordinary": ordinary, "failed_abort": failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument(
        "--original", action="store_true", help="Reproduce STEPYIELD1 without receiver failures"
    )
    args = parser.parse_args()
    sk.load_snapshot(args.source_root, generation=True)
    report = asyncio.run(suite(args.original))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
