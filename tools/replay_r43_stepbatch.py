"""STEPBATCH1. Offline r43 mixed-client replay. No server, tokenizer or GPU."""

import __future__

import argparse
import ast
import json
import sys
import time
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from types import FunctionType
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_finalstep as b


def reason(value):
    return None if value is None else str(value)


def engine(note, scheduler, plan, runner, clock):
    """Snapshot widths before mutation. The return boundary belongs to the call."""
    entries = {}
    rows = runner.sampled_token_ids
    for tag in plan.num_scheduled_tokens:
        req = scheduler.requests.get(tag)
        i = runner.req_id_to_index.get(tag)
        m = None
        if type(i) is int and i >= 0:
            if not rows:
                m = 0
            elif i < len(rows):
                m = len(rows[i])
        if req is None:
            state = "absent"
        elif req.is_finished():
            state = "finished"
        elif req.num_stale_output_tokens and req.drop_stale_output:
            state = "drop"
        else:
            state = "empty" if m == 0 else "planned"
        entries[tag] = {
            "client": req.client_index if req is not None else None,
            "index": i,
            "m": m,
            "before": state,
        }
    note.update(inputs=entries, return_ns=None, clients={})
    result = scheduler.update_from_output(plan, runner)
    note["return_ns"] = clock()
    for client, batch in result.items():
        groups, separate = [], []
        for obj in getattr(batch, "outputs", ()):
            tag, width = obj.request_id, len(obj.new_token_ids)
            entry = entries.get(tag)
            why = reason(obj.finish_reason)
            if (
                entry
                and entry["client"] == client
                and entry["before"] == "planned"
                and entry["m"] is not None
                and width
                and why not in ("abort", "error")
            ):
                groups.append({"tag": tag, "m": entry["m"], "s": width, "reason": why})
            else:
                separate.append((tag, width, why))
        note["clients"][client] = {
            "native_s": getattr(batch, "timestamp", None),
            "groups": groups,
            "other": separate,
            "finished": sorted(getattr(batch, "finished_requests", None) or ()),
        }
    return result


class PutTap:
    """An independent journal of returned puts, including later error propagation."""

    def __init__(self, client, tag, target, effects):
        self.client, self.tag, self.target, self.effects = client, tag, target, effects

    def put(self, value):
        # Only the synthetic packet has a single reason. Never inspect a mutable
        # packet after put() or infer that a returned put implies a read.
        kind = (
            "exception"
            if isinstance(value, Exception)
            else "error_packet"
            if getattr(value, "reason", None) is b.Finish.ERROR
            else "packet"
        )
        result = self.target.put(value)
        self.effects.append((self.client, self.tag, kind))
        return result


def processor(note, client, proc, outputs, native, clock):
    """One real process_outputs call on a client's slice. No per-row clock."""
    entered, reached = {}, []
    for out in outputs:
        tag = out.request_id
        state = proc.request_states.get(tag)
        if state is not None:
            state.reached = reached
            state.matched = False
        entered[tag] = {
            "seen": len(out.new_token_ids),
            "original": reason(out.finish_reason),
            "registered": state is not None,
        }
    note.update(
        client=client,
        entered=entered,
        reached=reached,
        return_ns=None,
        groups=None,
        returned_aborts=None,
    )
    response = proc.process_outputs(outputs, native)
    note["return_ns"] = clock()
    note["returned_aborts"] = list(response.reqs_to_abort)
    note["groups"] = [
        {
            "tag": r["tag"],
            "seen": entered[r["tag"]]["seen"],
            "f": r["width"],
            "original": entered[r["tag"]]["original"],
            "final": r["final"],
            "matched": r["matched"],
        }
        for r in reached
        if r["width"]
        and entered[r["tag"]]["original"] not in ("abort", "error")
        and r["final"] not in ("abort", "error")
    ]
    return response


def load_snapshot(root):
    """Load entire methods from the same four SHA-checked sources as FINALSTEP1."""
    global Processor, State, Envelope, hooks
    b.load_snapshot(root)
    trees = b.read_snapshot(root)

    def method(source, cls, name):
        """Extra original definitions from precisely the same verified snapshot."""
        (target,) = [c for c in trees[source].body if isinstance(c, ast.ClassDef) and c.name == cls]
        (fn,) = [n for n in target.body if isinstance(n, ast.FunctionDef) and n.name == name]
        assert not fn.decorator_list and not any(
            isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(fn)
        )
        scope = {"time": time}
        # read_snapshot verified every source byte before extracting whole methods.
        exec(  # noqa: S102
            compile(
                ast.Module(body=[fn], type_ignores=[]),
                source,
                "exec",
                flags=__future__.annotations.compiler_flag,
                dont_inherit=True,
            ),
            scope,
        )
        return scope[name]

    class Envelope(NS):
        timestamp = 0.0  # EngineCoreOutputs default, original post-init runs at construction
        __post_init__ = method(b.ENGINE, "EngineCoreOutputs", "__post_init__")

        def __init__(self, **kw):
            super().__init__(**kw)
            self.__post_init__()

    class Processor(b.Processor):
        @staticmethod
        def _trim_surplus_tokens(state, output, previous):
            b.Processor._trim_surplus_tokens(state, output, previous)
            state.matched = True

    class State(b.State):
        def make_request_output(self, ids, pool, finish, stop, kv, ec, error=None):
            # Evidence of reaching this point survives a later exception. No timestamp.
            self.reached.append(
                {
                    "tag": self.request_id,
                    "width": len(ids),
                    "final": reason(finish),
                    "matched": self.matched,
                }
            )
            return b.State.make_request_output(self, ids, pool, finish, stop, kv, ec, error=error)

    Collector.put = method(b.FRONT, "RequestOutputCollector", "put")
    Collector.get_nowait = method(b.FRONT, "RequestOutputCollector", "get_nowait")
    hooks = {
        k: method(b.FRONT, "OutputProcessor", k)
        for k in ("_finish_request", "_update_admission_stats", "propagate_error")
    }


class Collector:
    def __init__(self):
        # Empty-slot and exception branches only. No ordinary packet merging.
        self.output = None
        self.ready = NS(set=b.noop, clear=b.noop)


class Late(RuntimeError):
    pass


# Planned order. Each item lists client, runner width, scheduler length and EOS.
PLAN = {
    "cancel": (7, None, None, None),
    "active": (7, 5, None, None),
    "eos": (2, 6, None, 3),
    "empty": (2, 0, None, None),
    "double": (7, 6, 4, None),
    "held": (2, None, None, None),
    "quiet": (2, 3, None, None),
    "string": (7, 4, None, None),
    "gone": (2, 2, None, None),
    "drop": (7, 3, None, None),
    "late": (7, 5, None, 3),
    "tail": (7, 2, None, None),
}
ORDER = ("late", "gone", "string", "tail", "drop", "eos", "quiet", "double", "empty", "active")
EXTRA = {"old": 7, "other": 13, "foreign": 2}
CUTS = {"double": 2, "string": 1}


def inputs(order=ORDER, schedule=tuple(PLAN), native=True, engine_failure=False):
    _, sch = b.create()
    sch.requests, sch.running = {}, []
    sch.finished_req_ids_dict = defaultdict(set)
    if native:
        # Private function object with the original code and a test envelope.
        fn = b.Scheduler.update_from_output
        local = FunctionType(fn.__code__, dict(fn.__globals__, EngineCoreOutputs=Envelope))
        sch.update_from_output = local.__get__(sch)
    runner_rows, all_reqs, scheduled, drafts, actions = {}, {}, {}, {}, []
    for pos, (tag, (client, m, cap, eos)) in enumerate(PLAN.items(), 1):
        r, _ = b.create(prompt=2 if m == 0 else 1)
        r.request_id, r.client_index, r.probe, r.limit = tag, client, [], cap
        r.spec_decode_metrics = None
        n = 6 if m else 1
        scheduled[tag] = n
        r.num_in_flight_tokens = r.num_computed_tokens = n
        if n > 1:
            drafts[tag] = [0] * 5
        if m is not None:
            runner_rows[tag] = [100 * pos + j for j in range(m)]
            if eos is not None:
                runner_rows[tag][eos - 1] = b.EOS
        all_reqs[tag] = sch.requests[tag] = r
        sch.running.append(r)
    for tag, client in EXTRA.items():
        r, _ = b.create()
        r.request_id, r.client_index, r.probe = tag, client, []
        all_reqs[tag] = sch.requests[tag] = r
        sch.running.append(r)
    sch._connector_finished = lambda req: (req.request_id == "held", None)
    for key in ("cancel", "held", "old", "other"):
        assert sch.finish_requests([key], b.Status.FINISHED_ABORTED) == [all_reqs[key]]
    sch.grammar_compile_error_reqs.add("foreign")  # error outside the scheduled requests
    sch.running.remove(all_reqs["drop"])
    sch._preempt_request(all_reqs["drop"], None, drop_stale_output=True)

    def accept(req, values):
        actions.append((req.request_id, tuple(values)))
        return True

    def fail(*args, **kwargs):
        raise Late("scheduler_stats")

    sch.structured_output_manager = NS(accept_tokens=accept)
    if engine_failure:
        sch.make_stats = fail
    plan = NS(
        num_scheduled_tokens={k: scheduled[k] for k in schedule},
        total_num_scheduled_tokens=sum(scheduled.values()),
        scheduled_spec_decode_tokens=drafts,
        num_invalid_spec_tokens=None,
    )
    runner = NS(
        sampled_token_ids=[runner_rows[tag] for tag in order],
        req_id_to_index={tag: i for i, tag in enumerate(order)},
        logprobs=None,
        prompt_logprobs_dict={},
        prompt_token_id_logprobs_dict={},
        pooler_output=None,
        num_nans_in_logits=None,
        kv_connector_output=None,
        ec_connector_output=None,
        cudagraph_stats=None,
    )
    return (sch, plan, runner), all_reqs, actions, deepcopy(runner_rows)


def copied_outputs(batch):
    # FINALSTEP1 uses SimpleNamespace instead of msgspec. Supply omitted defaults
    # for the extra error row; leave all actual result fields as returned.
    outputs = deepcopy(getattr(batch, "outputs", []))
    for obj in outputs:
        for key in (
            "error",
            "pooling_output",
            "stop_reason",
            "kv_transfer_params",
            "ec_transfer_params",
            "routed_experts",
            "spec_decode_metrics",
            "new_sampling_mask",
            "new_logprobs",
        ):
            vars(obj).setdefault(key, None)
        obj.finished = obj.finish_reason is not None
    return outputs


def make_state(tag, client, observed, fail, trace, effects, queue):
    state = State() if observed else b.State()
    count = 0

    def update(ids, stop):
        nonlocal count
        trace.append((tag, "update", tuple(ids), stop))
        keep = CUTS.get(tag)
        count += len(ids) if keep is None else keep
        return "fixture" if keep is not None else None

    def logprobs(out):
        trace.append((tag, "logprobs", tuple(out.new_token_ids)))
        if tag == "late" and fail == "before_put":
            raise Late("before_put")

    def make(ids, reason, stop):
        trace.append((tag, "make", tuple(ids), reason, stop))
        return NS(owner=tag, ids=tuple(ids), reason=reason, stop=stop)

    state.__dict__.update(
        request_id=tag,
        external_req_id="shared",
        parent_req=None,
        output_kind="final" if tag == "quiet" else "delta",
        stream_interval=1,
        _new_completion_output=make,
        _new_request_output=lambda key, rows, *a, **kw: rows[0],
        detokenizer=NS(num_output_tokens=lambda: count, update=update),
        logprobs_processor=NS(update_from_output=logprobs),
        is_prefilling=False,
        streaming_input=False,
        queue=PutTap(client, tag, queue, effects) if observed else queue,
    )
    return state


class Queue(Collector):
    def __init__(self, trace, tag):
        super().__init__()
        self.trace, self.tag = trace, tag

    def put(self, value):
        super().put(value)
        self.trace.append((self.tag, "put", payload(value)))


def payload(value):
    if isinstance(value, Exception):
        return ("exception", type(value).__name__, value.args)
    if value is not None:
        return ("packet", value.owner, value.ids, value.reason, value.stop)


def frontend(client, rows, observed, fail, effects):
    p = Processor() if observed else b.Processor()
    for name, fn in hooks.items():
        setattr(p, name, fn.__get__(p))
    trace, slots = [], {}
    p.request_states = {}
    for row in rows:
        tag = row.request_id
        if tag == "gone":
            continue
        queue = slots[tag] = Queue(trace, tag)
        p.request_states[tag] = make_state(tag, client, observed, fail, trace, effects, queue)
    p.external_req_ids = {"shared": list(p.request_states)}
    p.admission_stats = None
    p.tracing_enabled = False
    p._update_stats_from_output = lambda st, out, *args: trace.append((st.request_id, "stats"))

    def done(state, reason, _):
        trace.append((state.request_id, "finished", reason))
        if state.request_id == "late" and fail == "after_put":
            raise Late("after_put")

    p._update_stats_from_finished = done
    return p, slots, trace


# Expected values do not depend on observed lengths. Different tags have
# deliberately distinct token sequences even when their widths coincide.
EXPECTED = {
    (7, "active"): ((200, 201, 202, 203, 204), None, None),
    (7, "double"): ((500, 501), "stop", "fixture"),
    (7, "string"): ((800,), "stop", "fixture"),
    (7, "late"): ((1100, 1101, 9999), "stop", None),
    (7, "tail"): ((1200, 1201), None, None),
    (2, "eos"): ((300, 301, 9999), "stop", None),
    (2, "foreign"): ((), "error", None),
}


def check_packets(client, trace, collected, fail):
    """Check all three stages, even when both branches produce the same wrong prefix."""
    expected = {tag: v for (c, tag), v in EXPECTED.items() if c == client}
    overwritten = set()
    if client == 7 and fail in ("before_put", "after_put"):
        del expected["tail"]
        overwritten.update(("active", "tail"))
        if fail == "before_put":
            del expected["late"]
            overwritten.add("late")

    made, written = [], []
    for tag, kind, *args in trace:
        if kind == "make":
            ids, finish, stop = args
            assert (ids, reason(finish), stop) == expected[tag], ("make", client, tag)
            made.append(tag)
        elif kind == "put" and args[0][0] == "packet":
            _, owner, ids, finish, stop = args[0]
            assert owner == tag and (ids, reason(finish), stop) == expected[tag], (
                "put",
                client,
                tag,
            )
            written.append(tag)
    assert sorted(made) == sorted(expected) and written == made
    assert set(collected) == set(expected) | overwritten | ({"quiet"} if client == 2 else set())
    for tag, packet in collected.items():
        if tag in overwritten:
            assert packet == ("exception", "Late", (fail,))
        elif tag == "quiet":
            assert packet is None
        else:
            kind, owner, ids, finish, stop = packet
            assert (
                kind == "packet" and owner == tag and (ids, reason(finish), stop) == expected[tag]
            ), ("get", client, tag)


def run(observe, *, fail=None, split=False, clock=time.monotonic_ns, **params):
    args, requests, grammar, original = inputs(engine_failure=fail == "engine", **params)
    s, plan, runner = args
    note = {"engine": {}, "calls": [], "effects": []}
    snap = {"front": {}, "grammar": grammar}
    try:
        result = (
            engine(note["engine"], *args, clock=clock)
            if observe
            else s.update_from_output(plan, runner)
        )
    except Late as error:
        snap["engine_exception"] = error.args
        result = {}
    snap["scheduler"] = (
        list(s.requests),
        [r.request_id for r in s.running],
        s.finished_req_ids,
        [
            (
                k,
                r.status,
                tuple(r._all_token_ids),
                tuple(r._output_token_ids),
                tuple(r.probe),
                r.num_computed_tokens,
                r.num_in_flight_tokens,
                r.num_stale_output_tokens,
            )
            for k, r in requests.items()
        ],
    )
    snap["runner"] = runner.sampled_token_ids
    snap["clients"] = []
    for client, batch in result.items():
        native = getattr(batch, "timestamp", None)
        rows = copied_outputs(batch)
        before = [(o.request_id, tuple(o.new_token_ids), o.finish_reason) for o in rows]
        snap["clients"].append((client, before, sorted(getattr(batch, "finished_requests", ()))))
        for tag, ids, reason in before:
            if tag == "foreign":
                assert not ids and reason is b.Finish.ERROR
                continue
            expected_client, width, cap, eos = PLAN[tag]
            assert client == expected_client and width
            assert ids == tuple(original[tag][: cap or eos or width])
        if not rows:
            continue
        p, slots, trace = frontend(client, rows, observe, fail, note["effects"])
        parts = (rows[:3], rows[3:]) if split and client == 7 else (rows,)
        returns, failures = [], []
        for part in parts:
            assert len(part) >= 2
            call = {}
            if observe:
                note["calls"].append(call)
            try:
                response = (
                    processor(call, client, p, part, native, clock)
                    if observe
                    else p.process_outputs(part, native)
                )
            except Late as error:
                # The earlier queue effects exist even though process_outputs did not return.
                prior = {tag: payload(q.output) for tag, q in slots.items()}
                failures.append((error.args, prior))
                p.propagate_error(error)
                break
            returns.append((response.request_outputs, response.reqs_to_abort))
        collected = {}
        for tag, q in slots.items():
            try:
                value = q.get_nowait()
            except Late as error:
                value = error
            collected[tag] = payload(value)
        # Independent exact oracle for the isolated slots in this matrix.
        check_packets(client, trace, collected, fail)
        snap["front"][client] = {
            "trace": trace,
            "returns": returns,
            "failures": failures,
            "collected": collected,
            "live": list(p.request_states),
            "external": p.external_req_ids,
            "after": [(o.request_id, tuple(o.new_token_ids)) for o in rows],
        }
        assert before == [
            (o.request_id, tuple(o.new_token_ids), o.finish_reason) for o in batch.outputs
        ]
    return snap, note


def pair(**params):
    plain, _ = run(False, **params)
    ticks = []

    def measured():
        t = time.monotonic_ns()
        ticks.append(t)
        return t

    watched, note = run(True, clock=measured, **params)
    assert plain == watched
    assert ticks == sorted(ticks)
    boundaries = [note["engine"], *note["calls"]]
    assert ticks == [entry["return_ns"] for entry in boundaries if entry["return_ns"] is not None]
    assert len(ticks) == (
        0
        if params.get("fail") == "engine"
        else 3 + int(params.get("split", False)) - int(bool(params.get("fail")))
    )
    effects = [
        (c, t[0], "error_packet" if t[2][0] == "packet" and t[2][3] is b.Finish.ERROR else t[2][0])
        for c, d in watched["front"].items()
        for t in d["trace"]
        if t[1] == "put"
    ]
    assert note["effects"] == effects
    return watched, note


def groups(note):
    """Match one synthetic call by client and unique internal tag, never arrival order."""
    source = {}
    for client, batch in note["engine"]["clients"].items():
        for row in batch["groups"]:
            key = client, row["tag"]
            assert key not in source, ("duplicate source", key)
            source[key] = row
    matched = {}
    for call in note["calls"]:
        client = call["client"]
        for out in call["groups"]:
            tag = out["tag"]
            key = client, tag
            assert key in source and tag not in matched, ("unbound or duplicate group", key)
            row = source[key]
            assert 0 < out["f"] <= out["seen"] == row["s"] <= row["m"], ("width", key)
            assert out["original"] == row["reason"], ("reason", key)
            matched[tag] = (
                client,
                row["m"],
                row["s"],
                out["seen"],
                out["f"],
                out["original"],
                out["final"],
                out["matched"],
            )
    return matched


def check_mixed(note, native=True):
    e = note["engine"]
    a = e["inputs"]
    assert len(a) == 12 and e["return_ns"] is not None
    assert a["cancel"]["before"] == "absent" and a["held"]["before"] == "finished"
    assert all(a[t]["index"] is None and a[t]["m"] is None for t in ("cancel", "held"))
    assert a["empty"]["m"] == 0 and a["drop"]["before"] == "drop"
    clients = e["clients"]
    assert set(clients) == {2, 7, 13}
    assert all((data["native_s"] is not None) == native for data in clients.values())
    assert clients[13]["groups"] == [] and clients[13]["finished"] == ["other"]
    assert clients[7]["finished"] == ["cancel", "double", "late", "old"]
    assert clients[2]["finished"] == ["eos", "foreign", "held"]
    assert clients[2]["other"] == [("foreign", 0, "error")]
    assert sum(len(c["groups"]) for c in clients.values()) == 8
    for client in (7, 2):
        tags = [
            k
            for k, entry in a.items()
            if entry["client"] == client and entry["before"] == "planned"
        ]
        assert [x["tag"] for x in clients[client]["groups"]] == tags
    calls = note["calls"]
    assert sum(len(call["groups"]) for call in calls) == 7
    assert groups(note) == {
        "active": (7, 5, 5, 5, 5, None, None, False),
        "eos": (2, 6, 3, 3, 3, "stop", "stop", False),
        "double": (7, 6, 4, 4, 2, "length", "stop", True),
        "quiet": (2, 3, 3, 3, 3, None, None, False),
        "string": (7, 4, 4, 4, 1, None, "stop", True),
        "late": (7, 5, 3, 3, 3, "stop", "stop", False),
        "tail": (7, 2, 2, 2, 2, None, None, False),
    }
    assert [tag for call in calls for tag in call["returned_aborts"]] == ["string"]
    (peer,) = [c for c in calls if c["client"] == 2]
    assert peer["entered"]["gone"]["registered"] is False
    assert [t for c, t, k in note["effects"] if c == 2] == ["eos", "foreign"]
    assert (2, "foreign", "error_packet") in note["effects"]
    assert not any(c["client"] == 13 for c in calls)


def check_failure(stage, split):
    snap, n = pair(fail=stage, split=split)
    parts = [c for c in n["calls"] if c["client"] == 7]
    failed = parts[-1]
    assert failed["return_ns"] is failed["returned_aborts"] is failed["groups"] is None
    assert not any(r["tag"] == "tail" for r in failed["reached"])
    assert "tail" in failed["entered"]
    data = snap["front"][7]
    ((ex, prior),) = data["failures"]
    assert ex == (stage,)
    written = ["active", "double", "string"] + (["late"] if stage == "after_put" else [])
    assert [t for c, t, k in n["effects"] if c == 7 and k == "packet"] == written
    assert [t for t, v in prior.items() if v is not None] == written
    assert [r["tag"] for call in parts for r in call["reached"]] == written
    assert prior["active"][0] == "packet" and data["collected"]["active"][0] == "exception"
    assert data["collected"]["double"] == prior["double"]
    assert data["collected"]["string"] == prior["string"]
    assert prior["tail"] is None and data["collected"]["tail"][0] == "exception"
    if split:
        assert parts[0]["return_ns"] is not None and parts[0]["returned_aborts"] == ["string"]
        assert data["returns"] == [([], ["string"])]
    else:
        assert not data["returns"]
    assert not any(t[0] == "tail" and t[1] != "put" for t in data["trace"])
    assert "string" not in data["live"] and "active" in data["live"]
    assert bool(prior["late"]) == (stage == "after_put")
    assert not snap["front"][2]["failures"]
    n["failure_effects"] = {
        "before_propagation": {k: v[0] if v else None for k, v in prior.items()},
        "after_propagation": {k: v[0] if v else None for k, v in data["collected"].items()},
    }
    return n


def suite():
    reference, mixed = pair()
    check_mixed(mixed)
    reverse, reordered = pair(order=tuple(reversed(ORDER)))
    check_mixed(reordered)
    # Changing runner indices alone must not change any externally visible result.
    assert reference["runner"] == reverse.pop("runner")[::-1]
    assert reverse == {k: v for k, v in reference.items() if k != "runner"}
    # Changing schedule order should change physical append order, not membership.
    alternate = (
        "eos",
        "double",
        "tail",
        "quiet",
        "empty",
        "cancel",
        "held",
        "string",
        "late",
        "active",
        "drop",
        "gone",
    )
    _, changed = pair(schedule=alternate)
    check_mixed(changed)
    assert list(mixed["engine"]["clients"]) == [7, 2, 13]
    assert list(changed["engine"]["clients"]) == [2, 7, 13]
    assert [r["tag"] for r in changed["engine"]["clients"][7]["groups"]] == [
        "double",
        "tail",
        "string",
        "late",
        "active",
    ]
    assert groups(changed) == groups(mixed)
    _, split = pair(split=True)
    check_mixed(split)
    assert [len(r["entered"]) for r in split["calls"]] == [3, 2, 4]
    no_stamp_snap, no_stamp = pair(native=False)
    check_mixed(no_stamp, native=False)
    assert no_stamp_snap == reference
    failed, no_return = pair(fail="engine")
    assert failed["engine_exception"] == ("scheduler_stats",)
    assert failed["scheduler"] == reference["scheduler"] and failed["runner"] == reference["runner"]
    assert no_return["engine"]["return_ns"] is None and not no_return["engine"]["clients"]
    assert not no_return["calls"] and not no_return["effects"]
    # Two deliberately incorrect joins on the main example.
    planned = [k for k in PLAN if k in ORDER]
    positional = [(tag, ORDER[i]) for i, tag in enumerate(planned) if tag != ORDER[i]]
    assert len(positional) == len(ORDER) == 10 and "cancel" not in ORDER
    assert mixed["engine"]["inputs"]["active"]["index"] == 9 and ORDER[0] == "late"
    assert mixed["engine"]["inputs"]["double"]["m"] == 6
    assert len(reference["runner"][ORDER.index("double")]) == 4
    cases = {
        "mixed": mixed,
        "runner_reversed": reordered,
        "schedule_changed": changed,
        "split": split,
        "missing_native": no_stamp,
        "scheduler_failure": no_return,
        "before_put": check_failure("before_put", False),
        "after_put": check_failure("after_put", False),
        "split_before_failure": check_failure("after_put", True),
    }
    return {
        "paired_batches": len(cases),
        "wrong_positional_joins": len(positional),
        "wrong_zip_example": positional[0],
        "cases": cases,
    }


def projection(data):
    for case in data["cases"].values():
        for call in [case["engine"], *case["calls"]]:
            call["returned"] = call.pop("return_ns") is not None
        for client in case["engine"]["clients"].values():
            client["native_present"] = client.pop("native_s") is not None
    return data


def slot_probe(observe, mode):
    """One real process_outputs call, then a synthetic failure of the producer.

    The parent and readiness signal are doubles. No second ordinary packet
    enters an occupied slot; merging two RequestOutputs is outside this probe.
    """
    (s, plan, runner), *_ = inputs()
    batch = s.update_from_output(plan, runner)[7]
    finished, sibling = [r for r in copied_outputs(batch) if r.request_id in ("double", "tail")]
    effects, call = [], {}
    proc, slots, trace = frontend(7, [finished, sibling], observe, None, effects)
    slot = slots["double"]
    shared = mode in ("shared", "shared_read")
    if shared:
        parent = NS(
            request_id="parent",
            external_req_id="shared",
            child_requests={"double", "tail"},
            get_outputs=lambda key, item: ([item], False),
        )
        proc.parent_requests = {"parent": parent}
        for state in proc.request_states.values():
            state.parent_req = parent
        proc.request_states["tail"].queue = PutTap(7, "tail", slot, effects) if observe else slot
    elif mode == "signal_failure":

        def fail_once():
            slot.ready.set = b.noop
            raise Late("signal")

        slot.ready.set = fail_once

    try:
        if observe:
            processor(call, 7, proc, [finished], batch.timestamp, time.monotonic_ns)
        else:
            proc.process_outputs([finished], batch.timestamp)
    except Late as error:
        assert error.args == ("signal",) and mode == "signal_failure"
        returned = False
    else:
        returned = True
    assert returned == (mode != "signal_failure")
    assert ("double" in proc.request_states) == (not returned)
    if shared:
        assert parent.child_requests == {"tail"}
    if observe:
        assert (call["return_ns"] is not None) == returned
        assert effects == ([(7, "double", "packet")] if returned else [])

    before = payload(slot.output)
    assert before == ("packet", "double", (500, 501), b.Finish.STOP, "fixture")
    read = payload(slot.get_nowait()) if mode == "shared_read" else None
    if mode == "shared_read":
        assert read == before
    proc.propagate_error(Late("producer"))
    try:
        after = payload(slot.get_nowait())
    except Late as error:
        assert error.args == ("producer",)
        after = payload(error)
    assert after == (before if mode == "isolated" else ("exception", "Late", ("producer",)))
    assert slot.get_nowait() is None
    return {
        "processor_returned": returned,
        "put_returned": any(t[1] == "put" and t[2] == before for t in trace),
        "before": before[0],
        "read_before_error": read is not None,
        "after": after[0],
    }, trace


def slot_pairs():
    result = {}
    for mode in ("isolated", "shared", "shared_read", "signal_failure"):
        plain, trace = slot_probe(False, mode)
        watched, observed = slot_probe(True, mode)
        assert plain == watched and trace == observed
        assert plain["put_returned"] == plain["processor_returned"]
        result[mode] = plain
    return result


def summarize(data, slots):
    """Retain the evidence for each boundary without storing a clock per row."""
    from hashlib import sha256

    core = data["cases"]["mixed"]
    replay_bytes = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    calls = {}
    for name, row in data["cases"].items():
        e = row["engine"]
        calls[name] = {
            "scheduler_returned": e["returned"],
            "native_clients": [k for k, v in e["clients"].items() if v["native_present"]],
            "slices": [
                {
                    "client": c["client"],
                    "size": len(c["entered"]),
                    "returned": c["returned"],
                    "aborts": c["returned_aborts"],
                }
                for c in row["calls"]
            ],
            "packets": sum(kind == "packet" for _, _, kind in row["effects"]),
        }
    return {
        "schema": "neuro.r43_stepbatch.v1",
        "paired_batches": len(calls),
        "projection_sha256": sha256(replay_bytes).hexdigest(),
        "wrong_positional_joins": data["wrong_positional_joins"],
        "scheduled": len(core["engine"]["inputs"]),
        "scheduler_groups": {k: len(v["groups"]) for k, v in core["engine"]["clients"].items()},
        "processor_groups": {
            tag: dict(
                zip(
                    ("client", "m", "s", "seen", "f", "original", "final", "matched"),
                    info,
                    strict=True,
                )
            )
            for tag, info in groups(core).items()
        },
        "put_effects": core["effects"],
        "failures": {
            k: v["failure_effects"] for k, v in data["cases"].items() if "failure_effects" in v
        },
        "calls": calls,
        "slot_pairs": slots,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--raw", action="store_true", help="Nine batches with local call timestamps")
    modes.add_argument(
        "--projection", action="store_true", help="Nine batches with clock presence only"
    )
    args = parser.parse_args()
    load_snapshot(args.source_root)
    data = suite()
    if not args.raw:
        data = projection(data)
        if not args.projection:
            data = summarize(data, slot_pairs())
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
