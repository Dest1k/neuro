"""One real r43 handler task, one synthetic envelope. No model or engine service."""

import argparse
import ast
import asyncio
import json
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_stepbatch as f

ASYNC_LLM = "v1/engine/async_llm.py"
TAGS = ("active", "double", "string", "late", "tail")
SIZES = (5, 3, 2, 1)
FAULTS = ("none", "before_put", "after_put", "raise_abort", "cancel_gap", "cancel_wait")
EXTRA = ("cancel_ready", "multi", "multi_after_put")


def load_snapshot(root):
    global CODE
    source = root / ASYNC_LLM
    raw = source.read_bytes()
    if (
        sha256(raw).hexdigest()
        != "1ae2a81f39dc56f7136ec9aa19aedc4dd2d3f39601228f00a43d2d18687009a9"
    ):
        raise ValueError(f"r43 source mismatch: {ASYNC_LLM}")
    f.load_snapshot(root)
    (cls,) = [
        n for n in ast.parse(raw).body if isinstance(n, ast.ClassDef) and n.name == "AsyncLLM"
    ]
    (node,) = [
        n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_run_output_handler"
    ]
    assert (node.lineno, node.end_lineno) == (856, 946) and not node.decorator_list
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(node))
    # Execute the entire unedited definition, including the coroutine, try and except.
    CODE = compile(ast.Module(body=[node], type_ignores=[]), ASYNC_LLM, "exec", dont_inherit=True)


class AbortFailure(RuntimeError):
    pass


class FakeCore:
    def __init__(self, envelope, fault, events):
        self.envelope, self.fault, self.events = envelope, fault, events
        self.signal = asyncio.get_running_loop().create_future()
        self.pending = None

    async def park(self, where):
        self.pending = asyncio.get_running_loop().create_future()
        self.signal.set_result(where)
        self.events.append(("waiting", where))
        try:
            await self.pending
        except asyncio.CancelledError:
            self.events.append(("interrupted", where))
            raise
        raise AssertionError("Unexpected normal resumption of a parked handler")

    async def get_output_async(self):
        if self.envelope is None:
            await self.park("next_input")
        batch, self.envelope = self.envelope, None
        self.events.append(("input", len(batch.outputs)))
        return batch

    async def abort_requests_async(self, keys):
        self.events.append(("abort_enter", tuple(keys)))
        if self.fault in ("cancel_wait", "cancel_ready"):
            await self.park("abort")
        if self.fault == "raise_abort":
            self.events.append(("abort_throw",))
            raise AbortFailure("synthetic")
        self.events.append(("abort_exit", tuple(keys)))


def observe(proc, core, log):
    """Extra pass-through taps only in the observed arm. No additional yield."""

    def process(rows, *args, **kwargs):
        log.append(("slice_enter", tuple(row.request_id for row in rows)))
        try:
            ret = proc.process_outputs(rows, *args, **kwargs)
        except BaseException as exc:
            log.append(("slice_throw", type(exc).__name__))
            raise
        log.append(("slice_return", tuple(ret.reqs_to_abort)))
        return ret

    async def abort(keys):
        try:
            result = await core.abort_requests_async(keys)
        except BaseException as exc:
            log.append(("await_throw", type(exc).__name__))
            raise
        log.append(("await_return", tuple(keys)))
        return result

    def propagate(exc):
        log.append(("propagate", type(exc).__name__, tuple(proc.request_states)))
        return proc.propagate_error(exc)

    return (
        NS(
            process_outputs=process,
            propagate_error=propagate,
            update_scheduler_stats=proc.update_scheduler_stats,
        ),
        NS(get_output_async=core.get_output_async, abort_requests_async=abort),
    )


def make_owner(size, proc, core, events):
    def logged(message):
        events.append(("caught", type(sys.exception()).__name__))

    scope = {
        "asyncio": asyncio,
        "envs": NS(VLLM_V1_OUTPUT_PROC_CHUNK_SIZE=size),
        "logger": NS(exception=logged),
        "get_elastic_ep_rank_retired": lambda: False,
    }
    exec(CODE, scope)  # noqa: S102 - full method from the pinned file only
    owner = NS(
        engine_core=core,
        output_processor=proc,
        output_handler=None,
        renderer=NS(mm_processor_cache=None),
        log_stats=False,
        logger_manager=None,
    )
    owner.start = scope["_run_output_handler"].__get__(owner)
    return owner


def packet_kind(packet):
    if packet is None:
        return None
    if isinstance(packet, Exception):
        return type(packet).__name__
    return "packet"


def take(queue):
    try:
        return queue.get_nowait()
    except (f.Late, AbortFailure) as exc:
        return exc


TAPS = {"slice_enter", "slice_return", "slice_throw", "await_return", "await_throw", "propagate"}


async def run(size, fault, probe):
    # Reuse the same five-output client and original process_outputs from STEPBATCH1.
    start_tasks = asyncio.all_tasks()
    (s, plan, runner), *_ = f.inputs()
    envelope = s.update_from_output(plan, runner)[7]
    envelope.outputs = f.copied_outputs(envelope)
    envelope.weight_version = envelope.scheduler_stats = None
    multi = fault in ("multi", "multi_after_put")
    failure = "after_put" if fault == "multi_after_put" else fault
    proc, slots, events = f.frontend(7, envelope.outputs, False, failure, [])
    if multi:
        # A second local STOP at the end of "active"; keep its entire prefix.
        detokenizer = proc.request_states["active"].detokenizer
        original_update = detokenizer.update

        def second_stop(ids, stop):
            result = original_update(ids, stop)
            assert result is None
            return "fixture"

        detokenizer.update = second_stop

    proc.update_scheduler_stats = lambda stats: events.append(("container_done",))
    core = FakeCore(envelope, fault, events)
    args = observe(proc, core, events) if probe else (proc, core)
    owner = make_owner(size, *args, events)
    handles = []

    def cancel(where):
        assert not task.done()
        events.append(("cancel_task", where))
        accepted = task.cancel()
        assert accepted

    if fault == "cancel_gap":
        done = proc._update_stats_from_finished

        def arm(state, reason, stats):
            done(state, reason, stats)
            if state.request_id == "string":
                handles.append(asyncio.get_running_loop().call_soon(cancel, "gap"))

        proc._update_stats_from_finished = arm

    owner.start()
    task = owner.output_handler
    assert isinstance(task, asyncio.Task)
    try:
        # Either the real handler ends by itself, or the test core reaches a
        # well-defined blocking await. A timeout is a failed test, never evidence.
        ready, _ = await asyncio.wait(
            (task, core.signal), timeout=1, return_when=asyncio.FIRST_COMPLETED
        )
        if not ready:
            raise TimeoutError("No observed task completion or blocking await")
        if core.signal in ready:
            where = core.signal.result()
            assert task not in ready and not core.pending.done()
            if fault == "cancel_ready":
                # Resolve the synthetic Future and cancel the consumer in the
                # same event-loop turn, before its queued continuation runs.
                assert where == "abort"
                core.pending.set_result("resolved")
                events.append(("future_ready", where))
            cancel(where)
        try:
            answer = await task
            assert answer is None
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            assert task.cancelled()
        assert task.done() and task is owner.output_handler
        if core.pending is not None:
            if fault == "cancel_ready":
                assert core.pending.done() and not core.pending.cancelled()
                assert core.pending.result() == "resolved"
            else:
                assert core.pending.cancelled()
        events.append(("task_end", "cancelled" if task.cancelled() else "returned"))
    finally:
        for handle in handles:
            handle.cancel()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        for future in (core.pending, core.signal):
            if future is not None and not future.done():
                future.cancel()

    assert asyncio.all_tasks() == start_tasks
    saved = {tag: q.output for tag, q in slots.items()}
    read = {tag: take(q) for tag, q in slots.items()}
    assert all(read[tag] is saved[tag] for tag in slots)
    assert all(take(q) is None for q in slots.values())
    for tag, obj in read.items():
        if obj is not None and not isinstance(obj, Exception):
            check_packet(tag, f.payload(obj), multi)

    # Exact differential evidence stays in memory. Persist labels and counts only.
    comparison = (
        [e for e in events if e[0] not in TAPS],
        [(row.request_id, tuple(row.new_token_ids), row.finish_reason) for row in envelope.outputs],
        proc.external_req_ids,
        list(proc.request_states),
        {tag: f.payload(obj) for tag, obj in read.items()},
        task.cancelled(),
    )
    public = []
    for event in events:
        if event[0] not in slots:
            public.append(event)
        elif event[1] == "stats":
            public.append(("processing", event[0]))
        elif event[1] == "put":
            payload = event[2]
            if payload[0] == "exception":
                public.append(("put_error", event[0], payload[1]))
            else:
                check_packet(event[0], payload, multi)
                public.append(("put", event[0], len(payload[2]), f.reason(payload[3])))
    return comparison, {
        "events": public,
        "remaining_states": list(proc.request_states),
        "read": {tag: packet_kind(obj) for tag, obj in read.items()},
        "extra_tasks": len(asyncio.all_tasks() - start_tasks),
    }


def expected_packet(tag, multi):
    if multi and tag == "active":
        return (200, 201, 202, 203, 204), "stop", "fixture"
    return f.EXPECTED[7, tag]


def check_packet(tag, packet, multi):
    kind, owner, ids, finish, stop = packet
    assert (kind, owner) == ("packet", tag)
    assert (ids, f.reason(finish), stop) == expected_packet(tag, multi), tag


def scenarios(extra=False):
    for size in SIZES:
        for fault in EXTRA if extra else FAULTS:
            if size == 5 and fault == "cancel_gap":
                continue  # no inter-slice yield
            yield size, fault


def check(size, fault, record):
    """Consume the exact trace in order; an event in the wrong phase is a failure."""
    assert size in SIZES and fault in FAULTS + EXTRA
    assert not (fault == "cancel_gap" and size == 5)
    assert record["extra_tasks"] == 0
    events = iter(record["events"])

    def expect(*event):
        actual = next(events, None)
        assert actual == event, (size, fault, actual, event)

    expect("input", 5)
    multi = fault in ("multi", "multi_after_put")
    posted = set()
    live = list(TAGS)
    error = None
    cancelled = False
    for start in range(0, len(TAGS), size):
        part = TAGS[start : start + size]
        expect("slice_enter", part)
        for tag in part:
            expect("processing", tag)
            if tag == "late" and fault == "before_put":
                error = "Late"
                break
            ids, finish, _ = expected_packet(tag, multi)
            expect("put", tag, len(ids), finish)
            posted.add(tag)
            if finish:
                live.remove(tag)
            if tag == "late" and fault in ("after_put", "multi_after_put"):
                error = "Late"
                break
        if error:
            expect("slice_throw", error)
            break
        # The engine has already finished "double" and "late"; only
        # processor-local stops need to travel back to it.
        keys = tuple(k for k in part if k == "string" or (multi and k == "active"))
        expect("slice_return", keys)
        if not keys:
            continue
        if fault == "cancel_gap":
            expect("cancel_task", "gap")
            cancelled = True
            break
        expect("abort_enter", keys)
        if fault == "raise_abort":
            error = "AbortFailure"
            expect("abort_throw")
            expect("await_throw", error)
            break
        if fault in ("cancel_wait", "cancel_ready"):
            expect("waiting", "abort")
            if fault == "cancel_ready":
                expect("future_ready", "abort")
            expect("cancel_task", "abort")
            expect("interrupted", "abort")
            expect("await_throw", "CancelledError")
            cancelled = True
            break
        expect("abort_exit", keys)
        expect("await_return", keys)
    else:
        # Successful handlers run continuously. Stop the test at the next input.
        expect("container_done")
        expect("waiting", "next_input")
        expect("cancel_task", "next_input")
        expect("interrupted", "next_input")
        cancelled = True

    if error:
        expect("caught", error)
        expect("propagate", error, tuple(live))
        for tag in live:
            expect("put_error", tag, error)
    expect("task_end", "cancelled" if cancelled else "returned")
    assert not list(events), "trailing events"
    assert record["remaining_states"] == live
    expected_read = {tag: "packet" if tag in posted else None for tag in TAGS}
    if error:
        expected_read.update(dict.fromkeys(live, error))
    assert record["read"] == expected_read


async def suite(original=False):
    initial = asyncio.all_tasks()
    results = {}
    cases = list(scenarios())
    if not original:
        cases.extend(scenarios(extra=True))
    for size, fault in cases:
        async with asyncio.timeout(3):
            plain, control = await run(size, fault, False)
            watched, record = await run(size, fault, True)
        assert plain == watched, (size, fault)
        visible = [e for e in record["events"] if e[0] not in TAPS]
        assert visible == control["events"] and record["read"] == control["read"]
        check(size, fault, record)
        results[f"{size}/{fault}"] = record
    assert initial == asyncio.all_tasks()
    return results


def main():
    if not __debug__:
        raise SystemExit("Replay requires Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument(
        "--original", action="store_true", help="Reproduce the original 23-case JSON"
    )
    args = parser.parse_args()
    load_snapshot(args.source_root)
    results = asyncio.run(suite(args.original))
    if args.original:
        print(
            json.dumps(
                {
                    "paired_cases": len(results),
                    "handler_tasks_awaited": 2 * len(results),
                    "extra_tasks": sum(row["extra_tasks"] for row in results.values()),
                    "cases": results,
                },
                indent=2,
            )
        )
    else:
        for name, record in results.items():
            print(json.dumps({"case": name, **record}, separators=(",", ":")))


if __name__ == "__main__":
    main()
