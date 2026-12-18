"""STEPADD1. Registration, local admission and late output with a paused synthetic sender."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_stepyield as sy

K, P = sy.KEY, "peer-1234abcd"
Q, R = "probe-1234abcd", "next-1234abcd"
EXTERNAL = {K: sy.EXT, P: "peer", Q: "probe", R: "next"}
PROMPTS = {K: [7], P: [8], Q: [9, 10, 11], R: [12]}


def packet(out, key, *, final=True):
    if out is None:
        return None
    (one,) = out.outputs
    assert out.request_id == EXTERNAL[key] and out.prompt_token_ids == PROMPTS[key]
    assert out.finished is final and one.finish_reason == ("stop" if final else None)
    return [out.request_id, list(one.token_ids)]


class Case(sy.Trial):
    abort_keys = tuple(EXTERNAL)
    admission_stats = None

    def __init__(self, mode, limit="requests"):
        super().__init__(False, False)
        self.mode = mode
        self.reject = mode.startswith("reject")
        self.scheduler_config = NS(
            max_num_queued_reqs=(1 if self.reject else 2) if limit == "requests" else None,
            max_num_queued_tokens=2 if limit == "tokens" else None,
        )
        assert limit in ("requests", "tokens")
        # Replace the single-request harness's admission stub with complete r43 methods.
        for name in sy.sk.ADMISSION_METHODS:
            setattr(self, name, self.scope[name].__get__(self))
        self.scope["random_uuid"] = lambda: "1234abcd" + "0" * 24
        prepare = self.input_processor.process_inputs

        def process_inputs(key, *args, **kw):
            req = prepare(key, *args, **kw)
            req.prompt_token_ids = list(PROMPTS[req.request_id + "-1234abcd"])
            return req

        self.input_processor.process_inputs = process_inputs
        parent = Exception if mode == "reject_plain" else self.scope["VLLMClientError"]
        self.overflow = self.scope["QueueOverflowError"] = type("QueueOverflowError", (parent,), {})
        self.token_error = self.scope["MaxQueuedTokensError"] = type(
            "MaxQueuedTokensError", (parent,), {}
        )
        self.notices = []
        self.scope["logger"].debug = lambda fmt, *args: self.notices.append(args)
        self.entered = asyncio.Event()
        self.release = asyncio.get_running_loop().create_future()
        self.queues, self.closed, self.puts = {}, [], []
        self.attempts, self.returned = [], []
        self.states, self.written = {}, {}
        self.peer = self.new_generator(EXTERNAL[P])
        self.generators = [self.gen, self.peer]
        owner = self

        class Tap(self.collector):
            def __init__(self, kind, key):
                super().__init__(kind, key)
                assert key not in owner.queues
                owner.queues[key] = self

            def put(self, item):
                assert self.output is None and self.request_id not in owner.written
                super().put(item)
                assert self.output is item and self.ready.is_set()
                owner.written[self.request_id] = item
                owner.puts.append(
                    [self.request_id, packet(item, self.request_id, final=item.finished)]
                )

            def close(self):
                super().close()
                owner.closed.append(self.request_id)

        self.scope["RequestOutputCollector"] = Tap

    async def registered(self, req):
        """Only this fake add_request_async suspends a submission."""
        key = req.request_id
        p = self.output_processor
        assert p.request_states[key].queue is self.queues[key]
        assert p.external_req_ids.get(req.external_req_id) == [key]
        assert key not in self.states
        self.states[key] = p.request_states[key]
        self.attempts.append(key)
        if key == K:
            self.entered.set()
            await self.release
        self.returned.append(key)

    def maps(self, *expected, decoded=()):
        p = self.output_processor
        assert list(p.request_states) == list(expected)
        assert dict(p.external_req_ids) == {EXTERNAL[k]: [k] for k in expected}
        for key in expected:
            state = p.request_states[key]
            assert state is self.states[key] and state.queue is self.queues[key]
            assert state.request_id == state.queue.request_id == key
            assert state.is_prefilling == (key not in decoded)
        assert self.get_num_unfinished_requests() == len(expected)
        assert self.get_num_queued_tokens() == sum(
            len(PROMPTS[k]) for k in expected if k not in decoded
        )
        return {
            "states": list(p.request_states),
            "external": {k: list(v) for k, v in p.external_req_ids.items()},
            "unfinished": self.get_num_unfinished_requests(),
            "queued_tokens": self.get_num_queued_tokens(),
        }

    async def row(self, key, token, *, final=True):
        assert self.parked.is_set() and self.feed.empty()
        self.submit([token], final, key=key)
        await self.parked.wait()
        assert self.feed.empty() and not self.output_handler.done()

    def retained(self, key, final=True):
        q = self.queues[key]
        assert q.output is (None if key in self.closed else self.written.get(key))
        assert q.ready.is_set() == (q.output is not None)
        return packet(q.output, key, final=final)


def verify_frames(c, frames, q):
    # At the outer assignment the coroutine has not returned the collector.
    assert frames[c.generate.__code__]["q"] is None
    for func in (c.add_request, c._add_request):
        assert frames[func.__code__]["queue"] is q


def suspended(c, t):
    g = c.gen
    a = g.ag_await
    inner = a.cr_await
    stub = inner.cr_await
    assert stub.cr_code is Case.registered.__code__
    assert stub.cr_frame.f_locals["self"] is c
    assert not t.done() and not c.release.done()
    verify_frames(
        c, {f.f_code: f.f_locals for f in (g.ag_frame, a.cr_frame, inner.cr_frame)}, c.queues[K]
    )


async def failure(c, t, expected):
    try:
        await t
    except (asyncio.CancelledError, Exception) as exc:
        if asyncio.current_task().cancelling():
            raise
        if c.reject:
            cause = exc if c.mode == "reject_client" else exc.__cause__
            assert type(cause) is c.overflow
            assert type(exc) is (
                c.overflow if c.mode == "reject_client" else sy.EngineGenerateError
            )
        elif c.mode == "cancel":
            assert (
                isinstance(exc, asyncio.CancelledError) and t.cancelled() and c.release.cancelled()
            )
            cause = exc
        else:
            assert type(exc) is sy.EngineGenerateError and exc.__cause__ is expected
            cause = expected
        frames = {}
        for e in (exc, cause):
            tb = e.__traceback__
            while tb:
                frames[tb.tb_frame.f_code] = tb.tb_frame.f_locals
                tb = tb.tb_next
        verify_frames(c, frames, c.queues[K])
        assert (Case.registered.__code__ in frames) == (not c.reject)
        assert (c.check_admission.__code__ in frames) == c.reject
        assert c.gen.ag_frame is None
        return {
            "outcome": type(exc).__name__,
            "origin": type(cause).__name__,
            "generate_q": None,
            "inner_queue": K,
        }
    raise AssertionError("Expected add failure")


async def consume(c, g, t, key, token):
    out = await t
    assert out is c.written[key]
    result = packet(out, key)
    assert c.queues[key].output is None and not c.queues[key].ready.is_set()
    assert result == [EXTERNAL[key], [token]]
    try:
        await anext(g)
    except StopAsyncIteration:
        assert g.ag_frame is None
        return result
    raise AssertionError("Unexpected additional yield")


async def run(mode, limit=None, late=None):
    base = asyncio.all_tasks()
    c, readers = Case(mode, limit or "requests"), []
    success = mode == "ok"
    try:
        peer = asyncio.create_task(anext(c.peer))
        readers.append(peer)
        await c.parked.wait()
        before = c.maps(P)
        assert not peer.done() and c.peer.ag_frame.f_locals["q"] is c.queues[P]
        neighbor = c.output_processor.request_states[P]
        target = asyncio.create_task(anext(c.gen))
        readers.append(target)
        paused = error = None
        if not c.reject:
            await c.entered.wait()
            suspended(c, target)
            paused = {"generate_q": None, "inner_queue": K, "maps": c.maps(P, K)}
            assert c.attempts == [P, K] and c.returned == [P]
            if success:
                c.release.set_result(None)
                await asyncio.sleep(0)
                assert not target.done() and c.gen.ag_frame.f_locals["q"] is c.queues[K]
                assert c.gen.ag_await.cr_code is c.collector.get.__code__
            elif mode == "cancel":
                assert target.cancel()
            else:
                error = RuntimeError("synthetic submission failure")
                c.release.set_exception(error)
        if success:
            outcome = {"outcome": "waiting_get", "generate_q": K}
        else:
            outcome = await failure(c, target, error)
        assert set(c.queues) == {P, K} and c.queues[P] is not c.queues[K]
        assert c.entered.is_set() == (not c.reject)
        assert c.attempts == ([P] if c.reject else [P, K])
        assert c.returned == ([P, K] if success else [P])
        assert c.notices == ([(K, 1, 1, 1)] if c.reject else [])
        assert not c.puts and not c.aborts and not c.closed and not c.sent
        after = c.maps(P) if c.reject else c.maps(P, K)
        assert neighbor is c.output_processor.request_states[P] and not peer.done()
        if limit is None:
            report = await original_result(c, success, before, paused, outcome, after, peer, target)
        else:
            report = await capacity(c, limit, late, peer, readers)
        assert not c.handler_errors and not c.aborts and not c.sent
        assert asyncio.all_tasks() - base == {c.output_handler}
        closed = c.closed.copy()
    finally:
        for reader in readers:
            if not reader.done():
                reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        if not c.release.done():
            c.release.cancel()
        for generator in c.generators:
            await generator.aclose()
        if c.output_handler is not None:
            c.output_handler.cancel()
            await asyncio.gather(c.output_handler, return_exceptions=True)
    assert c.output_handler.cancelled() and all(t.done() for t in readers)
    assert c.release.done() and asyncio.all_tasks() == base
    assert not c.aborts and not c.sent and c.closed == closed
    report["tasks_after_cleanup"] = 0
    return report


async def original_result(c, success, before, paused, outcome, after, peer, target):
    await c.row(P, 33)
    other = await consume(c, c.peer, peer, P, 33)
    assert c.closed == [P] and c.puts == [[P, other]]
    alone = c.maps() if c.reject else c.maps(K)
    q = c.queues[K]
    assert q.output is None and not q.ready.is_set()
    normal = None
    if success:
        await c.row(K, 11)
        normal = await consume(c, c.gen, target, K, 11)
    assert c.gen.ag_frame is None and target.done() and peer.done()
    no_reader = c.maps() if success or c.reject else c.maps(K)
    assert c.closed == ([P, K] if success else [P])
    # Counterfactual late STOP after the consumer has exited in every arm.
    await c.row(K, 91)
    after_late = c.maps()
    slot = c.retained(K)
    orphan = not success and not c.reject
    assert slot == ([EXTERNAL[K], [91]] if orphan else None)
    assert q.ready.is_set() == orphan
    assert c.puts == [[P, other]] + ([[K, normal]] if success else [[K, slot]] if orphan else [])
    assert c.closed == ([P, K] if success else [P]) and not c.aborts and not c.sent
    assert c.queues[P].output is None and not c.queues[P].ready.is_set()
    report = {
        "before": before,
        "paused": paused,
        "created": list(c.queues),
        "attempted": c.attempts,
        "returned": c.returned,
        "admission_reject": c.notices,
        "action": outcome,
        "after_action": after,
        "peer_yield": other,
        "after_peer": alone,
        "target_yield": normal,
        "consumer_gone": no_reader,
        "after_late_stop": after_late,
        "unread": slot,
        "ready": q.ready.is_set(),
        "puts": c.puts,
        "close": c.closed,
        "abort": c.aborts,
        "abort_sink": c.sent,
        "live_tasks": ["output_handler"],
    }
    return report


def counts(snapshot):
    return [snapshot["unfinished"], snapshot["queued_tokens"]]


async def start(c, key, readers, *, deny=None):
    """Run a new generate through admission before supplying any output."""
    generator = c.new_generator(EXTERNAL[key])
    c.generators.append(generator)
    task = asyncio.create_task(anext(generator))
    readers.append(task)
    if deny is not None:
        try:
            await task
        except (c.overflow, c.token_error) as error:
            assert type(error) is deny and generator.ag_frame is None
            assert key in c.queues and key not in c.states and key not in c.attempts
            assert c.queues[key].output is None and not c.queues[key].ready.is_set()
            return None
        raise AssertionError("expected local rejection")
    await asyncio.sleep(0)
    assert not task.done() and generator.ag_frame.f_locals["q"] is c.queues[key]
    assert generator.ag_await.cr_code is c.collector.get.__code__ and c.returned[-1] == key
    return generator, task


async def capacity(c, limit, late, peer, readers):
    # Keep P in prefill while observing a new request Q. Supply at most
    # one output to the abandoned collector; no RequestOutput.add is needed.
    assert c.mode in ("raise", "cancel") and late in ("stop", "delta", "absent")
    assert c.gen.ag_frame is None
    initial = c.maps(P, K)
    if late != "absent":
        await c.row(K, 91, final=late == "stop")
    remaining = () if late == "stop" else (K,)
    decoded = (K,) if late == "delta" else ()

    def state(*keys):
        return c.maps(*keys, decoded=decoded)

    before = state(P, *remaining)
    deny = None
    if limit == "requests" and late != "stop":
        deny = c.overflow
    if limit == "tokens" and late == "absent":
        deny = c.token_error
    probe = await start(c, Q, readers, deny=deny)
    if deny is None:
        assert not c.notices
        peak = state(P, *remaining, Q)
        await c.row(Q, 44)
        await consume(c, *probe, Q, 44)
    else:
        expected = (Q, 2, 1, 2) if limit == "requests" else (Q, 2, 2)
        assert c.notices == [expected]
        peak = state(P, *remaining)
    assert state(P, *remaining) == before and not peer.done()
    await c.row(P, 33)
    peer_value = await consume(c, c.peer, peer, P, 33)
    alone = state(*remaining)
    # Once P has exited, either isolated limit has room for a new reader.
    again = await start(c, R, readers)
    state(*remaining, R)
    await c.row(R, 55)
    await consume(c, *again, R, 55)
    assert state(*remaining) == alone
    trial = [Q] if deny is None else []
    assert c.attempts == [P, K, *trial, R] and c.returned == [P, *trial, R]
    assert c.closed == [*trial, P, R] and not c.aborts and not c.sent
    retained = c.retained(K, final=late == "stop")
    assert retained == ([EXTERNAL[K], [91]] if late != "absent" else None)
    assert c.queues[K].ready.is_set() == (late != "absent")
    return {
        "mode": c.mode,
        "limit": limit,
        "late": late,
        "initial": counts(initial),
        "before_probe": counts(before),
        "during_probe": counts(peak),
        "probe_prompt_tokens": len(PROMPTS[Q]),
        "rejection": deny.__name__ if deny is not None else None,
        "peer_yield": peer_value,
        "after_peer": counts(alone),
        "subsequent_yield": packet(c.written[R], R),
        "target_registered": K in c.output_processor.request_states,
        "unread": retained,
        "close": c.closed,
    }


async def suite(original):
    async with asyncio.timeout(5):
        cases = {
            m: await run(m) for m in ("ok", "reject_client", "reject_plain", "cancel", "raise")
        }
        for left, right in [("reject_client", "reject_plain"), ("cancel", "raise")]:
            assert dict(cases[left], action=None) == dict(cases[right], action=None)
        if original:
            return cases
        extra = [
            await run(mode, limit, late)
            for mode in ("cancel", "raise")
            for limit in ("requests", "tokens")
            for late in ("absent", "delta", "stop")
        ]
    return {"original": cases, "admission": extra}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument(
        "--original", action="store_true", help="Reproduce the original STEPADD1 JSON"
    )
    args = parser.parse_args()
    sy.sk.load_snapshot(args.source_root, generation=True)
    print(json.dumps(asyncio.run(suite(args.original)), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
