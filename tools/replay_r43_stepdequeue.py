"""STEPDEQUEUE1. Offline after ABORT decoding. No client or transport."""

import __future__

import argparse
import ast
import enum
import json
import queue
import sys
from collections import defaultdict, deque
from concurrent.futures import Future
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS
from typing import cast

if not __debug__:
    raise RuntimeError("Assertions required")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_finalstep as b

CORE = "v1/engine/core.py"


def load_snapshot(root):
    global S, Kind, Shutdown, Core, Scheduler
    raw = (root / CORE).read_bytes()
    if (
        sha256(raw).hexdigest()
        != "9d38f615eb8ede57a1250f5962ff9a5693f74adece8cea5e4ec6f46b616b075e"
    ):
        raise ValueError(f"r43 source mismatch: {CORE}")
    trees = b.read_snapshot(root)
    trees[CORE] = ast.parse(raw, filename=CORE)
    b.load_snapshot(root)
    S = b.Status
    scope = {
        "cast": cast,
        "Future": Future,
        "ModelRunnerOutput": NS,
        "__name__": "probe",
        "enum": enum,
        "IntEnum": enum.IntEnum,
        "RequestStatus": S,
        "SupportsHMA": type("UnusedHMA", (), {}),
        "queue": queue,
        "DEBUG": 10,
        "logger": NS(isEnabledFor=lambda level: False, debug=b.noop),
    }

    def original(path, owner, names=()):
        (cls,) = [c for c in trees[path].body if isinstance(c, ast.ClassDef) and c.name == owner]
        nodes = (
            [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
            if names
            else [cls]
        )
        assert len(nodes) == len(names or [cls])
        unit = ast.Module(body=nodes, type_ignores=[])
        assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(unit))
        executable = compile(
            unit, path, "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True
        )
        exec(executable, scope)  # noqa: S102 - entire methods from hash-checked files
        if not names:
            return scope[owner]
        return {n: scope.pop(n) for n in names}

    Kind = original(b.ENGINE, "EngineCoreRequestType")
    Shutdown = original(CORE, "EngineShutdownState")
    Core = type(
        "Core",
        (),
        {
            **original(
                CORE,
                "EngineCore",
                (
                    "abort_requests",
                    "_process_aborts_queue",
                    "add_request",
                    "step",
                    "step_with_batch_queue",
                    "post_step",
                ),
            ),
            **original(
                CORE,
                "EngineCoreProc",
                (
                    "_process_input_queue",
                    "_process_engine_step",
                    "_handle_client_request",
                    "has_work",
                    "is_running",
                    "_reject_add_in_shutdown",
                    "_reject_add_while_paused",
                ),
            ),
        },
    )
    Scheduler = type(
        "Scheduler",
        (b.Scheduler,),
        original(
            b.SCHED,
            "Scheduler",
            (
                "get_request_counts",
                "has_finished_requests",
                "_update_after_schedule",
                "_drain_deferred_frees",
                "_free_cow_retained_blocks",
                "_update_from_kv_xfer_finished",
                "_connector_finished",
                "_set_kv_fetch_stage",
                "_is_blocked_waiting_status",
                "_holds_kv_blocks",
                "_enqueue_waiting_request",
                "add_request",
            ),
        ),
    )


class Waiting(list):
    add_request = list.append

    def remove_requests(self, requests):
        self[:] = [r for r in self if r not in requests]


class Memory:
    """Record the API boundaries only. Distinct fake blocks per request."""

    def __init__(self, s):
        self.s = s
        self.block_pool = self
        self.events = []
        self.pending = {}
        self.freed = []
        self.popped = []
        self.accounted = {}
        self.take_events = b.noop

    def event(self, op, key, *detail):
        self.events.append((op, key, self.s.sched_step_seq, self.s.processed_step_seq, *detail))

    def remove_skipped_blocks(self, request_id, processed_computed_tokens, num_prompt_tokens):
        assert request_id not in self.accounted
        self.accounted[request_id] = processed_computed_tokens

    def get_block_ids_for_computed_tokens(self, request_id, num_computed_tokens):
        return ([request_id],)

    def free(self, r):
        self.freed.append(r)
        self.event("manager.free", r.request_id)

    def check_free_order(self, *expected):
        assert len(self.freed) == len(expected)
        assert all(got is want for got, want in zip(self.freed, expected, strict=True))

    def pop_blocks_for_free(self, r):
        key = r.request_id
        self.event("manager.pop", key)
        self.popped.append(r)
        assert key not in self.pending
        self.pending[key] = (key + ".a", key + ".b")
        return list(self.pending[key])

    def free_blocks(self, blocks):
        group = list(blocks)
        assert group
        key = group[0].split(".")[0]
        assert key in self.pending and tuple(group) == self.pending[key][::-1]
        del self.pending[key]
        self.event("pool.free_blocks", key, group)


def request(key, state=None):
    if state is None:
        state = S.RUNNING
    r, _ = b.create()
    r.request_id, r.status, r.client_index = key, state, 1 if key in ("peer", "next") else 0
    r.spec_decode_metrics = r.limit = r.kv_transfer_params = r.ec_transfer_params = None
    r.probe, r.last_sched_seq = [], 0
    r.abort_immediately = r.use_structured_output = False
    return r


def setup(defer=False):
    _, defaults = b.create()
    s = Scheduler()
    vars(s).update(vars(defaults))
    # Drop only the FINALSTEP1 single-row test doubles shadowing these methods.
    del s._connector_finished, s._set_kv_fetch_stage
    mem = Memory(s)

    def finished(r, block_ids):
        assert block_ids == [r.request_id]
        mem.event("connector.finished", r.request_id, r.status.name)
        return r.request_id in ("held", "done"), None

    vars(s).update(
        requests={},
        running=[],
        waiting=Waiting(),
        kv_holding_waiting=Waiting(),
        _kv_fetch_stages=None,
        num_waiting_for_streaming_input=0,
        finished_recving_kv_req_ids=set(),
        failed_recving_kv_req_ids=set(),
        finished_req_ids_dict=defaultdict(set),
        spec_decode_metrics_level="none",
        defer_block_free=defer,
        sched_step_seq=0,
        processed_step_seq=0,
        deferred_frees=deque(),
        kv_cache_manager=mem,
        encoder_cache_manager=NS(free=lambda r: mem.event("encoder.free", r.request_id)),
        vllm_config=NS(kv_transfer_config=NS(is_kv_producer=False, is_kv_consumer=defer)),
        kv_cache_config=NS(kv_cache_groups=[None]),
        connector=NS(
            request_finished=finished,
            on_new_request=b.noop,
            get_kv_connector_stats=b.noop,
            take_events=b.noop,
            update_connector_output=b.noop,
        ),
        structured_output_manager=NS(accept_tokens=lambda r, ids: True),
        get_grammar_bitmask=b.noop,
    )
    core = Core()
    vars(core).update(
        scheduler=s,
        aborts_queue=queue.Queue(),
        input_queue=queue.Queue(),
        batch_queue=deque(),
        batch_queue_size=2,
        engines_running=False,
        is_mm_encoder_only=False,
        is_pooling_model=False,
        shutdown_state=Shutdown.RUNNING,
        reject_new_requests=False,
        process_input_queue_block=False,
        _notify_idle_state_callbacks=b.noop,
        _should_throttle_prefills=lambda: False,
        log_error_detail=lambda _: nullcontext(),
        capture_iteration_details=lambda _: nullcontext(),
        _attach_iteration_details=b.noop,
        _attach_weight_version=b.noop,
    )
    s.has_requests = lambda: bool(s.running or s.waiting or s.kv_holding_waiting)
    return core, s, mem


def receive(core, keys):
    # Starting fixture matches the two enqueue operations at core.py:1990-1998.
    core.aborts_queue.put_nowait(keys)
    core.input_queue.put_nowait((Kind.ABORT, keys))


def plan(s, counts):
    p = NS(
        num_scheduled_tokens=counts,
        total_num_scheduled_tokens=sum(counts.values()),
        scheduled_spec_decode_tokens={},
        num_invalid_spec_tokens=None,
        has_structured_output_requests=False,
        pending_structured_output_tokens=False,
    )
    # Synthetic schedule driver. Match scheduler.py:1629-1635 before the actual hook.
    if s.defer_block_free and p.total_num_scheduled_tokens:
        s.sched_step_seq += 1
    s._update_after_schedule(p)
    return p


class RowIndex(dict):
    def __init__(self, rows):
        super().__init__((key, i) for i, key in enumerate(rows))
        self.reads = []

    def __getitem__(self, key):
        self.reads.append(key)
        return super().__getitem__(key)


def result(rows, sending=(), receiving=()):
    transfer = None
    if sending or receiving:
        transfer = NS(
            finished_sending=sending,
            finished_recving=receiving,
            failed_recving=None,
            invalid_block_ids=None,
            kv_connector_stats=None,
        )
    return NS(
        sampled_token_ids=list(rows.values()),
        req_id_to_index=RowIndex(rows),
        logprobs=None,
        prompt_logprobs_dict={},
        prompt_token_id_logprobs_dict={},
        pooler_output=None,
        num_nans_in_logits=None,
        kv_connector_output=transfer,
        ec_connector_output=None,
        cudagraph_stats=None,
    )


def resolved(value):
    future = Future()
    future.set_result(value)
    return future


def active(s, key):
    r = request(key)
    s.requests[key] = r
    s.running.append(r)
    return r


def watch(s):
    original = s.finish_requests
    calls = []

    def record(keys, status):
        before = list(keys)
        changed = original(keys, status)
        # finish_requests iterates a set, which has no guaranteed key order.
        calls.append(
            {
                "received": before,
                "changed": sorted(r.request_id for r in changed),
                "scheduled": s.sched_step_seq,
                "processed": s.processed_step_seq,
            }
        )
        return changed

    s.finish_requests = record
    return calls


def invoke(core, s, steps):
    # Only the finite synthetic scheduler and executor inputs are supplied here.
    todo = deque(steps)

    def schedule(_):
        counts, result = todo.popleft()
        out = plan(s, counts)
        core.model_executor.execute_model = lambda output, non_block: resolved(result)
        core.model_executor.sample_tokens = lambda grammar, non_block: resolved(result)
        return out

    s.schedule = schedule
    s.has_requests = lambda: bool(todo)
    core.model_executor = NS()


def check_delivery(outputs, packets=(), finished=()):
    """Check all clients, including those with only a completion notice."""
    expected = {}
    for client, key, tokens in packets:
        expected.setdefault(client, ([], set()))[0].append((key, tokens))
    for client, keys in finished:
        expected.setdefault(client, ([], set()))[1].update(keys)
    actual = {
        client: (
            [(row.request_id, list(row.new_token_ids)) for row in getattr(value, "outputs", ())],
            set(getattr(value, "finished_requests", ()) or ()),
        )
        for client, value in outputs.items()
    }
    assert actual == expected, (actual, expected)
    return sum(len(rows) for rows, _ in actual.values())


def mixed(first, defer, include_rows):
    core, s, mem = setup(defer)
    a, h, peer, nxt, done = [active(s, k) for k in ("active", "held", "peer", "next", "done")]
    assert s.finish_requests(["done"], S.FINISHED_STOPPED) == [done]
    assert done.is_finished() and s.requests["done"] is done
    remote = request("remote", S.WAITING_FOR_REMOTE_KVS)
    s.add_request(remote)
    assert remote in s.kv_holding_waiting and remote in s.deferred_waiting
    calls = watch(s)
    groups = [
        ["active", "active", "held", "unknown", "done", "remote"],
        ["active", "held", "unknown"],
    ]
    rows = {"peer": [41]}
    if include_rows:
        rows.update(held=[23], active=[31])
    # Step 1, an empty step, and step 2 in FIFO order. Only nonempty steps
    # advance the deferred-free fence. The first two calls just fill the queue.
    core.batch_queue_size = 3
    late = result(rows)
    invoke(
        core,
        s,
        [
            ({"active": 3, "held": 2, "peer": 1}, late),
            ({}, result({})),
            ({"next": 1}, result({"next": [52]})),
        ],
    )
    assert core.step_with_batch_queue() == (None, True)
    assert core.step_with_batch_queue() == (None, False)
    assert (a.num_in_flight_tokens, h.num_in_flight_tokens) == (3, 2)
    assert len(core.batch_queue) == 2
    if first == "fast":
        core._process_input_queue()  # ABORT becomes available after this ordinary pass
    for keys in groups:
        receive(core, keys)
    assert not calls and a.status == h.status == S.RUNNING and "active" in s.requests
    assert core.input_queue.qsize() == core.aborts_queue.qsize() == 2
    if first == "input":
        core._process_input_queue()
        assert len(calls) == 2 and core.aborts_queue.qsize() == 2
        assert "active" not in s.requests and h.is_finished() and h.num_in_flight_tokens == 2

    # In the fast-first case the inputs are pending until the next regular drain.
    first_out, executed = core.step_with_batch_queue()
    assert executed and late.req_id_to_index.reads == ["peer"]
    first_count = check_delivery(
        first_out, [(1, "peer", [41])], [(0, ["done", "active", "held", "remote"])]
    )
    assert first_out[0].finished_requests == {"done", "active", "held", "remote"}
    assert core.aborts_queue.empty()
    if first == "fast":
        assert len(calls) == 1 and core.input_queue.qsize() == 2
        core._process_input_queue()
    assert core.input_queue.empty()
    combined = [key for group in groups for key in group]
    expected_inputs = groups + [combined] if first == "input" else [combined] + groups
    assert [q["received"] for q in calls] == expected_inputs
    assert [q["changed"] for q in calls] == [["active", "held", "remote"], [], []]
    assert all(r.status == S.FINISHED_ABORTED for r in (a, h, remote))
    assert done.status == S.FINISHED_STOPPED and "unknown" not in s.requests
    assert s.running == [peer, nxt] and not s.kv_holding_waiting and not s.deferred_waiting
    assert "active" not in s.requests and all(k in s.requests for k in ("done", "held", "remote"))
    assert (a.num_in_flight_tokens, h.num_in_flight_tokens, peer.num_in_flight_tokens) == (3, 0, 0)
    assert not a._output_token_ids and not h._output_token_ids and peer._output_token_ids == [41]
    assert mem.accounted["active"] == mem.accounted["held"] == 0
    assert a.last_sched_seq == h.last_sched_seq == int(defer)

    def state():
        return {
            "scheduled": s.sched_step_seq,
            "processed": s.processed_step_seq,
            "pending": [x[0] for x in s.deferred_frees],
            "active_calls": [ev[0] for ev in mem.events if ev[1] == "active"],
        }

    after_first = state()
    empty, executed = core.step_with_batch_queue()
    assert not executed and not empty and state() == after_first
    after_empty = state()
    last, executed = core.step_with_batch_queue()
    assert not executed and not core.batch_queue
    last_count = check_delivery(last, [(1, "next", [52])])
    after_second = state()
    assert not s.deferred_frees and not mem.pending
    assert after_first["pending"] == ([2] if first == "fast" and defer else [])
    assert (after_first["processed"], after_empty["processed"], after_second["processed"]) == (
        (1, 1, 2) if defer else (0, 0, 0)
    )
    assert not any(ev[0].startswith("manager.") and ev[1] != "active" for ev in mem.events)
    empty_cleanup = plan(s, {})
    assert not s.finished_req_ids and s.has_finished_requests()
    # Same connector type, distinct completion paths. No extra ABORT required.
    assert not s.update_from_output(empty_cleanup, result({}, sending=["done", "held"]))
    assert set(s.requests) == {"remote", "peer", "next"} and s.has_finished_requests()
    assert not s.update_from_output(plan(s, {}), result({}, receiving=["remote"]))
    assert not s.has_finished_requests() and set(s.requests) == {"peer", "next"}
    assert peer._output_token_ids == [41] and nxt._output_token_ids == [52]
    assert all(r.status == S.RUNNING and r.num_in_flight_tokens == 0 for r in (peer, nxt))

    by_request = {
        k: [(ev[0], *ev[2:]) for ev in mem.events if ev[1] == k]
        for k in ("active", "held", "remote", "done")
    }
    for k, events in by_request.items():
        expected = ["connector.finished", "encoder.free"]
        expected += (
            ["manager.pop", "pool.free_blocks"] if k == "active" and defer else ["manager.free"]
        )
        assert [ev[0] for ev in events] == expected
    assert not any(ev[1] in ("peer", "next", "unknown") for ev in mem.events)
    assert len(mem.freed) == 4 - int(defer)
    assert {id(r) for r in mem.freed} == {
        id(r) for r in ([h, remote, done] if defer else [a, h, remote, done])
    }
    assert [id(r) for r in mem.popped] == ([id(a)] if defer else [])
    if defer:
        fence = 1 if first == "input" else 2
        assert by_request["active"][-2][1] == fence
        assert by_request["active"][-1][2] == fence
    return {
        "abort_calls": calls,
        "finished_notice": sorted(first_out[0].finished_requests),
        "detached_active_counter": a.num_in_flight_tokens,
        "held_counter": h.num_in_flight_tokens,
        "after_first": after_first,
        "after_empty": after_empty,
        "after_second": after_second,
        "calls_by_request": by_request,
        "peer_outputs": first_count + last_count,
    }


def stale():
    core, s, mem = setup()
    h, peer = active(s, "held"), active(s, "peer")
    h.limit, h.resumable, h.streaming_queue = 1, True, deque()
    first = plan(s, {"held": 1})
    pending = plan(s, {"held": 3, "peer": 1})
    h.num_output_placeholders = 3  # synthetic asynchronous lookahead
    first_out = s.update_from_output(first, result({"held": [1]}))
    check_delivery(first_out, [(0, "held", [1])])
    assert h.status == S.WAITING_FOR_STREAMING_REQ and h in s.kv_holding_waiting
    assert h.drop_stale_output and s.num_waiting_for_streaming_input == 1

    def remaining():
        return (h.num_in_flight_tokens, h.num_stale_output_tokens)

    before = remaining()
    receive(core, ["held", "held"])
    core._process_input_queue()
    after_abort = remaining()
    assert h.status == S.FINISHED_ABORTED and s.num_waiting_for_streaming_input == 0
    assert s.requests["held"] is h and not s.kv_holding_waiting
    core._process_aborts_queue()
    assert before == after_abort == (3, 3)
    late = result({"held": [2, 3, 4], "peer": [8]})
    out = s.update_from_output(pending, late)
    check_delivery(out, [(1, "peer", [8])], [(0, ["held"])])
    assert late.req_id_to_index.reads == ["peer"] and h._output_token_ids == [1]
    assert remaining() == (0, 0) and s.requests["held"] is h
    assert not any(ev[0] == "manager.free" for ev in mem.events)
    check_delivery(s.update_from_output(plan(s, {}), result({}, sending=["held"])))
    assert "held" not in s.requests and s.requests["peer"] is peer
    n = len(mem.events)
    try:
        # Deliberately invalid duplicate KV completion, distinct from a repeat ABORT.
        s._update_from_kv_xfer_finished(NS(finished_recving=[], finished_sending=["held"]))
    except AssertionError:
        assert len(mem.events) == n
    else:
        raise AssertionError("duplicate KV completion unexpectedly accepted")
    return {
        "before": before,
        "after_abort": after_abort,
        "after_late": remaining(),
        "extra_output_from_held": h.num_output_tokens - 1,
        "duplicate_kv": "AssertionError",
    }


def direct_step():
    core, s, mem = setup()
    a, peer = active(s, "active"), active(s, "peer")

    def execute(plan, non_block):
        receive(core, ["active", "active"])
        assert a.status == S.RUNNING and not mem.events
        return resolved(result({"peer": [7], "active": [9]}))

    s.schedule = lambda _: plan(s, {"active": 1, "peer": 1})
    core.model_executor = NS(execute_model=execute)
    calls = watch(s)
    out, executed = core.step()
    check_delivery(out, [(1, "peer", [7])], [(0, ["active"])])
    assert executed and a.status == S.FINISHED_ABORTED
    assert core.aborts_queue.empty() and core.input_queue.qsize() == 1
    core._process_input_queue()
    assert [r["changed"] for r in calls] == [["active"], []]
    assert peer.status == S.RUNNING and not a._output_token_ids
    return calls


def registration():
    core, s, mem = setup()
    calls = watch(s)
    r = request("new", S.WAITING)
    core.input_queue.put_nowait((Kind.ADD, (r, 0)))
    receive(core, ["new", "new"])
    core._process_aborts_queue()
    assert "new" not in s.requests and not mem.events
    core._process_input_queue()
    assert r.status == S.FINISHED_ABORTED and not s.waiting and not s.requests
    assert [r["changed"] for r in calls] == [[], ["new"]]
    return calls


def idle():
    core, s, mem = setup()
    calls = watch(s)
    receive(core, ["unknown"])
    core._process_input_queue()
    assert core.input_queue.empty() and core.aborts_queue.qsize() == 1
    core._process_input_queue()
    assert core.aborts_queue.empty() and len(calls) == 1 and not mem.events
    return calls


def reuse():
    # Counterexample only, deliberately violating the single-lifetime assumption.
    core, s, mem = setup()
    s.connector = None
    old = active(s, "same")
    new = request("same", S.WAITING)
    receive(core, ["same"])
    core.input_queue.put_nowait((Kind.ADD, (new, 0)))
    core._process_input_queue()
    assert old.status == S.FINISHED_ABORTED and new.status == S.WAITING
    assert s.requests["same"] is new
    core._process_aborts_queue()
    assert new.status == S.FINISHED_ABORTED and "same" not in s.requests
    mem.check_free_order(old, new)
    return {"first": old.status.name, "second": new.status.name, "distinct_objects": old is not new}


def fixed_fence(first):
    # Hold the schedule frontier constant while swapping only the drain order.
    core, s, mem = setup(True)
    a, peer = active(s, "active"), active(s, "peer")
    one = plan(s, {"active": 1})
    two = plan(s, {"peer": 1})
    calls = watch(s)
    receive(core, ["active", "active"])
    drains = [core._process_input_queue, core._process_aborts_queue]
    for consume in drains if first == "input" else reversed(drains):
        consume()
    assert [r["changed"] for r in calls] == [["active"], []]
    assert a.last_sched_seq == 1 and s.deferred_frees[0][0] == 2
    assert len(mem.popped) == 1 and mem.popped[0] is a and not mem.freed
    check_delivery(s.update_from_output(one, result({"active": [4]})), finished=[(0, ["active"])])
    assert "active" in mem.pending and s.processed_step_seq == 1
    check_delivery(s.update_from_output(two, result({"peer": [8]})), [(1, "peer", [8])])
    assert not mem.pending and s.processed_step_seq == 2 and peer.status == S.RUNNING
    return mem.events


def blocked_head():
    core, s, mem = setup(True)
    active(s, "active")
    active(s, "peer")
    one = plan(s, {"active": 1})
    # CoW retention for a step without a token write. Copy completion is fenced
    # to the next nonempty step, while a later request-free can use fence 1.
    copy = ["copy.a", "copy.b"]
    mem.pending["copy"] = tuple(reversed(copy))
    s._free_cow_retained_blocks(copy, s.sched_step_seq + 1)
    empty = plan(s, {})
    receive(core, ["active"])
    core._process_input_queue()
    core._process_aborts_queue()
    sequence = [fence for fence, _ in s.deferred_frees]
    assert sequence == [2, 1]
    check_delivery(s.update_from_output(one, result({"active": [1]})), finished=[(0, ["active"])])
    check_delivery(s.update_from_output(empty, result({})))
    assert s.processed_step_seq == 1 and set(mem.pending) == {"copy", "active"}
    two = plan(s, {"peer": 1})
    check_delivery(s.update_from_output(two, result({"peer": [8]})), [(1, "peer", [8])])
    releases = [(e[1], e[3]) for e in mem.events if e[0] == "pool.free_blocks"]
    assert releases == [("copy", 2), ("active", 2)] and not mem.pending
    assert [e[4] for e in mem.events if e[0] == "pool.free_blocks"] == [
        ["copy.a", "copy.b"],
        ["active.b", "active.a"],
    ]
    return {"fences": sequence, "pool_calls": releases}


def suite():
    profiles = {}
    for first in ("input", "fast"):
        for defer in (False, True):
            full = mixed(first, defer, True)
            absent = mixed(first, defer, False)
            assert full == absent
            profiles[first + ("_deferred" if defer else "_direct")] = full
    same = fixed_fence("input")
    assert same == fixed_fence("fast")
    return {
        "mixed_variants": 8,
        "late_rows_with_and_without_equal": True,
        "profiles": profiles,
        "fixed_frontier_both_orders": same,
        "blocked_head": blocked_head(),
        "stale": stale(),
        "step": direct_step(),
        "early_before_add": registration(),
        "idle": idle(),
        "forced_key_reuse": reuse(),
    }


def process_step(core, history, execute=True):
    """Run the pinned driver and observe exactly what it put on the output queue."""
    assert core.output_queue.empty()
    assert core._process_engine_step() is execute
    outputs = {}
    while not core.output_queue.empty():
        client, envelope = core.output_queue.get_nowait()
        assert client not in outputs
        outputs[client] = envelope
    history.append(
        {
            "packets": [
                [client, row.request_id, len(row.new_token_ids)]
                for client, value in sorted(outputs.items())
                for row in getattr(value, "outputs", ())
            ],
            "finished": [
                [client, key]
                for client, value in sorted(outputs.items())
                for key in sorted(getattr(value, "finished_requests", None) or ())
            ],
        }
    )
    return outputs


def split_enqueue(case):
    """Pause the synthetic producer between the two writes. No concurrent threads."""
    core, s, mem = setup()
    calls = watch(s)
    core.step_fn = core.step
    core.output_queue = queue.Queue()
    queued = []
    core.check_for_draft_tokens = False
    adding = case == "pending_add"
    idle_case = case == "idle"
    early_poll = case == "active_input"
    after_drain = case == "after_drain"
    assert adding or idle_case or early_poll or after_drain or case == "active_fast"
    peer = None if idle_case else active(s, "peer")
    if adding:
        target = request("new", S.WAITING)
    elif idle_case:
        target = None
    else:
        target = active(s, "active")
    key = target.request_id if target else "unknown"
    keys = [key, key]

    def snapshot():
        return {
            "changed": [c["changed"] for c in calls],
            "target": target.status.name if key in s.requests else None,
            "pending_fast": core.aborts_queue.qsize(),
            "pending_input": core.input_queue.qsize(),
            "manager_frees": len(mem.freed),
        }

    # The first poll can see the fast write with the ordinary FIFO still empty.
    if idle_case or early_poll:
        core.aborts_queue.put_nowait(keys)
    core._process_input_queue()
    if idle_case or early_poll:
        between = snapshot()
        assert not calls and not mem.events
        assert between["pending_fast"] == int(early_poll)
        core.input_queue.put_nowait((Kind.ABORT, keys))

    if idle_case:
        check_delivery(process_step(core, queued, execute=False))
        row_reads = []
    else:
        rows = {"peer": [8]} if adding else {"active": [7], "peer": [8]}
        late = result(rows)
        s.schedule = lambda _: plan(s, dict.fromkeys(rows, 1))

        def execute(batch, non_block):
            if adding:
                core.input_queue.put_nowait((Kind.ADD, (target, 0)))
            if not early_poll and not after_drain:
                core.aborts_queue.put_nowait(keys)
            return resolved(late)

        core.model_executor = NS(execute_model=execute)
        original = s.update_from_output
        if after_drain:
            # The fast queue was empty when step() checked it for this iteration.
            def inject(batch, output):
                core.aborts_queue.put_nowait(keys)
                return original(batch, output)

            s.update_from_output = inject
        out = process_step(core, queued)
        s.update_from_output = original
        row_reads = late.req_id_to_index.reads
        assert row_reads == (["active", "peer"] if after_drain else ["peer"])
        if after_drain:
            check_delivery(out, [(0, "active", [7]), (1, "peer", [8])])
            assert target.status == S.RUNNING and not calls
        elif adding:
            check_delivery(out, [(1, "peer", [8])])
            assert key not in s.requests and core.input_queue.qsize() == 1
        else:
            check_delivery(out, [(1, "peer", [8])], [(0, ["active"])])
            assert target.status == S.FINISHED_ABORTED
        if not early_poll:
            between = snapshot()
            core.input_queue.put_nowait((Kind.ABORT, keys))

    # Ordinary ABORT is handled on the next poll, after its preceding ADD, if any.
    core._process_input_queue()
    assert core.input_queue.empty()
    if after_drain:
        assert target.status == S.FINISHED_ABORTED and core.aborts_queue.qsize() == 1
        s.schedule = lambda _: plan(s, {"peer": 1})
        core.model_executor.execute_model = lambda batch, non_block: resolved(result({"peer": [9]}))
        check_delivery(process_step(core, queued), [(1, "peer", [9])], [(0, ["active"])])
    assert core.aborts_queue.empty()
    assert all(c["received"] == keys for c in calls)
    changed = [c["changed"] for c in calls]
    if idle_case:
        assert changed == [[]] and not mem.events
    else:
        assert changed == ([[], [key]] if adding else [[key], []])
        assert target.status == S.FINISHED_ABORTED and key not in s.requests
        assert s.requests == {"peer": peer} and peer.status == S.RUNNING
        mem.check_free_order(target)
    return {
        "between": between,
        "changed": changed,
        "manager_frees": len(mem.freed),
        "first_step_row_reads": row_reads,
        "output_queue": queued,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--original", action="store_true", help="Reproduce the initial 16 cases")
    args = parser.parse_args()
    load_snapshot(args.source_root)
    report = suite()
    if not args.original:
        report["between_writes"] = {
            case: split_enqueue(case)
            for case in ("active_fast", "active_input", "pending_add", "idle", "after_drain")
        }
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
