"""FINALSTEP1. Offline branch replay from a pinned, partial r43 source snapshot."""

import __future__

import argparse
import ast
import enum
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS

if not __debug__:
    raise RuntimeError("Run with assertions enabled")

KEY = "synthetic-only"
EOS = 9999
SCHED = "v1/core/sched/scheduler.py"
REQ = "v1/request.py"
ENGINE = "v1/engine/__init__.py"
FRONT = "v1/engine/output_processor.py"


# Only these four modules supply definitions. No imports from the donor tree.
SOURCE_DIGESTS = {
    SCHED: "ac2bd3f58cfb8f7b2e8ccb1c60b4d186a0445c10d11d8236962fb87c3ca1e323",
    REQ: "dd7c30bf8b0894dc123a739c299c0133566f8cc075b081e45905f1c29506e69d",
    ENGINE: "733a21948cc1b6ff4e00907120febd0e4eac993eab19474b3ac8a801497c4115",
    FRONT: "2ebe108d90d38c6a0c65d1b34d1d6c3f9aba33224e340acd590cf922be1ef201",
}


def read_snapshot(root):
    data = {}
    for name, digest in SOURCE_DIGESTS.items():
        raw = (root / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"r43 source mismatch: {name}")
        data[name] = raw
    return {name: ast.parse(raw, filename=name) for name, raw in data.items()}


def noop(*args, **kwargs):
    pass


def fixture_stop(req, max_model_len):
    # External branch stimulus only. NOT a reconstruction of sched.utils.check_stop.
    assert req.num_tokens < max_model_len
    req.probe.append(("post_append", req.num_output_tokens))
    if req._output_token_ids[-1] == EOS:
        req.status = Status.FINISHED_STOPPED
    elif req.num_output_tokens == req.limit:
        req.status = Status.FINISHED_LENGTH_CAPPED
    else:
        return False
    return True


def extract(trees):
    # Only complete, unmodified definitions from the SHA-locked files.
    env = {
        "__name__": "probe",
        "enum": enum,
        "defaultdict": defaultdict,
        "logger": NS(error=noop),
        "check_stop": fixture_stop,
        "remove_all": lambda xs, ys: [x for x in xs if x not in ys],
        "EngineCoreOutput": NS,
        "EngineCoreOutputs": NS,
        "OutputProcessorOutput": NS,
        "RequestOutputKind": NS(FINAL_ONLY="final", DELTA="delta"),
    }

    def run(p, nodes):
        unit = ast.Module(body=nodes, type_ignores=[])
        assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(unit))
        # read_snapshot pins every byte before any definition is compiled.
        code = compile(
            unit, p, "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True
        )
        exec(code, env)  # noqa: S102

    def one(p, name):
        (node,) = [n for n in trees[p].body if isinstance(n, ast.ClassDef) and n.name == name]
        return node

    def assign(p, name):
        (node,) = [
            n
            for n in trees[p].body
            if isinstance(n, ast.Assign)
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id == name
        ]
        return node

    def methods(p, cls, names):
        chosen = [n for n in one(p, cls).body if isinstance(n, ast.FunctionDef) and n.name in names]
        assert len(chosen) == len(names) == len({n.name for n in chosen})
        run(p, chosen)
        return type(cls, (), {n.name: env.pop(n.name) for n in chosen})

    run(ENGINE, [assign(ENGINE, "FINISH_REASON_STRINGS"), one(ENGINE, "FinishReason")])
    run(REQ, [one(REQ, "RequestStatus"), assign(REQ, "_FINISHED_REASON_MAP")])
    scheduler = methods(
        SCHED,
        "Scheduler",
        {
            "update_from_output",
            "_update_request_with_output",
            "_handle_stopped_request",
            "_preempt_request",
            "finish_requests",
            "_free_request",
            "_free_blocks",
            "_free_request_blocks",
            "_request_blocks_can_be_freed",
            "make_spec_decoding_stats",
        },
    )
    request = methods(
        REQ,
        "Request",
        {
            "append_output_token_ids",
            "update_block_hashes",
            "num_tokens",
            "num_output_tokens",
            "num_encoder_inputs",
            "has_encoder_inputs",
            "is_finished",
            "get_finished_reason",
            "take_events",
            "take_prefill_stats",
        },
    )
    processor = methods(FRONT, "OutputProcessor", {"process_outputs", "_trim_surplus_tokens"})
    state = methods(FRONT, "RequestState", {"make_request_output"})
    return scheduler, request, processor, state, env["RequestStatus"], env["FinishReason"]


def load_snapshot(root):
    global Scheduler, Request, Processor, State, Status, Finish
    Scheduler, Request, Processor, State, Status, Finish = extract(read_snapshot(root))


def create(prompt=1):
    r, s = Request(), Scheduler()
    r.__dict__.update(
        request_id=KEY,
        client_index=0,
        status=Status.RUNNING,
        _output_token_ids=[],
        _all_token_ids=[0] * prompt,
        num_prompt_tokens=prompt,
        _block_hasher=None,
        num_in_flight_tokens=0,
        num_stale_output_tokens=0,
        drop_stale_output=False,
        num_computed_tokens=0,
        num_output_placeholders=0,
        spec_token_ids=[],
        num_preemptions=0,
        mm_features=[],
        pooling_params=None,
        sampling_params=NS(num_logprobs=None),
        resumable=False,
        stop_reason=None,
        events=[],
        prefill_stats=None,
        trace_headers=None,
        num_nans_in_logits=0,
    )
    s.__dict__.update(
        requests={KEY: r},
        running=[r],
        waiting=NS(prepend_request=noop, remove_requests=noop),
        kv_holding_waiting=NS(remove_requests=noop),
        deferred_waiting=set(),
        reset_preempted_req_ids=set(),
        _inflight_prefills=set(),
        aux_output_connector=None,
        encoder_cache_manager=NS(free=noop),
        kv_cache_manager=NS(free=noop, take_events=noop),
        _set_kv_fetch_stage=noop,
        _connector_finished=lambda r: (False, None),
        finished_req_ids=set(),
        finished_req_ids_dict=None,
        log_stats=False,
        spec_decode_metrics_level="detailed",
        max_model_len=1024,
        num_sampled_tokens_per_step=1,
        defer_block_free=False,
        perf_metrics=None,
        is_mm_encoder_only=False,
        grammar_compile_error_reqs=set(),
        encoder_cache_mismatch_reqs=set(),
        ec_connector=None,
        connector=None,
        make_stats=noop,
        return_sampling_mask=False,
    )
    return r, s


def frontend(out, previous, keep, gone=False, final_only=False):
    # A separate list, as at a process boundary. No IPC and no tokenizer.
    copy = deepcopy(out)
    copy.error = None
    copy.finished = copy.finish_reason is not None
    calls, packets = [], []
    count = previous

    def update(ids, stopped):
        nonlocal count
        calls.append(("detokenize", len(ids)))
        count += len(ids) if keep is None else keep
        return None if keep is None else "fixture"

    def build(ids, finish, stop):
        calls.append(("make", len(ids)))
        return NS(width=len(ids), reason=finish)

    def put(packet):
        calls.append(("queue", packet.width))
        packets.append(packet)

    p = Processor()
    state = State()
    state.__dict__.update(
        output_kind="final" if final_only else "delta",
        stream_interval=1,
        external_req_id=KEY,
        parent_req=None,
        _new_completion_output=build,
        _new_request_output=lambda key, outputs, *a, **kw: outputs[0],
        detokenizer=NS(num_output_tokens=lambda: count, update=update),
        logprobs_processor=NS(update_from_output=noop),
        is_prefilling=False,
        streaming_input=False,
        queue=NS(put=put),
    )
    p.request_states = {} if gone else {KEY: state}
    p._update_stats_from_output = lambda _, o, *args: calls.append(("stats", len(o.new_token_ids)))
    p._finish_request = p._update_stats_from_finished = noop
    p.tracing_enabled = False
    response = p.process_outputs([copy])
    assert not response.request_outputs
    if gone:
        assert not calls and not response.reqs_to_abort
        return None, None, calls, None
    width = len(out.new_token_ids)
    target = width if keep is None else keep
    assert 0 < target <= width and copy.new_token_ids == out.new_token_ids[:target]
    expected = [("stats", width), ("detokenize", width)]
    if not final_only or copy.finished or keep is not None:
        expected.extend([("make", target), ("queue", target)])
        (packet,) = packets
        assert packet.reason is (Finish.STOP if keep is not None else out.finish_reason)
    else:
        assert not packets
        packet = None
    assert calls == expected
    assert response.reqs_to_abort == ([KEY] if keep is not None and not copy.finished else [])
    return len(copy.new_token_ids), bool(response.reqs_to_abort), calls, packet


def inputs(ids, drafts, nans=0):
    n = drafts + 1
    plan = NS(
        num_scheduled_tokens={KEY: n},
        total_num_scheduled_tokens=n,
        scheduled_spec_decode_tokens={KEY: [0] * drafts},
        num_invalid_spec_tokens=None,
    )
    runner = NS(
        sampled_token_ids=[ids],
        req_id_to_index={KEY: 0},
        logprobs=None,
        prompt_logprobs_dict={},
        prompt_token_id_logprobs_dict={},
        pooler_output=None,
        num_nans_in_logits={KEY: nans},
        kv_connector_output=None,
        ec_connector_output=None,
        cudagraph_stats=None,
    )
    return plan, runner


def two_pending(drop):
    # Synthetic entry counters. Deliverable stale output blocks rescheduling
    # (scheduler.py 989-994). Only the drop fixture has a newer in-flight step.
    r, s = create()
    r.limit = None
    r.probe = []
    r.spec_decode_metrics = None
    s.structured_output_manager = NS(accept_tokens=lambda *_: True)
    pending = [inputs([1, 2], 1), inputs([3, EOS, 5, 6], 5)]
    r.num_computed_tokens = r.num_in_flight_tokens = 8
    s.running.remove(r)
    s._preempt_request(r, None, drop_stale_output=drop)
    assert r.num_stale_output_tokens == 8
    fresh = int(drop)
    if drop:
        r.status = Status.RUNNING
        s.running.append(r)
        r.num_in_flight_tokens += fresh
        r.num_computed_tokens = r.num_output_placeholders = fresh
    widths = []
    for (plan, runner), remaining in zip(pending, (6, 0), strict=True):
        result = s.update_from_output(plan, runner)
        assert r.num_in_flight_tokens == remaining + fresh
        assert r.num_stale_output_tokens == remaining
        assert r.num_computed_tokens == r.num_output_placeholders == fresh
        if drop:
            assert not result and not r._output_token_ids and not r.probe
            widths.append(0)
        else:
            (out,) = result[0].outputs
            assert out.finish_reason is (None if remaining else Finish.STOP)
            assert out.new_token_ids == ([1, 2] if remaining else [3, EOS])
            widths.append(len(out.new_token_ids))
    if drop:
        assert r.status == Status.RUNNING and KEY in s.requests
    else:
        assert r._output_token_ids == [1, 2, 3, EOS] and KEY not in s.requests
    return widths


def step(
    pair,
    raw,
    drafts=5,
    *,
    eos=None,
    length=None,
    action="normal",
    trim=None,
    gone=False,
    final_only=False,
    nans=0,
):
    r, s = pair
    assert r.status == Status.RUNNING and s.requests[KEY] is r
    base = r.num_output_tokens
    assert 0 <= raw <= drafts + 1 and (not drafts or raw)
    assert eos is None or length is None
    target = eos or length or raw
    assert target <= raw
    ids = list(range(base + 1, base + raw + 1))
    if eos is not None:
        ids[eos - 1] = EOS
    original = tuple(ids)  # scheduler mutates the list, including the runner alias
    r.limit = base + length if length is not None else None
    r.probe = []

    def accept(req, values):
        assert tuple(values) == original[:target]
        r.probe.append(("grammar", len(values)))
        return action != "grammar_error"

    r.spec_decode_metrics = NS(
        observe=lambda **kv: r.probe.append(
            ("accepted_drafts", kv["num_accepted"], r.num_computed_tokens)
        )
    )
    s.structured_output_manager = NS(accept_tokens=accept)
    n = drafts + 1
    plan, runner = inputs(ids, drafts, nans)
    # Synthetic schedule counters at entry (no synthetic clock).
    r.num_computed_tokens += n
    r.num_in_flight_tokens += n
    if action in ("cancel_removed", "cancel_retained"):
        if action == "cancel_retained":
            s._connector_finished = lambda req: (True, None)
        assert s.finish_requests([KEY], Status.FINISHED_ABORTED) == [r]
        assert (KEY in s.requests) == (action == "cancel_retained")
    stale = action in ("preempt_drop", "preempt_deliver")
    if stale:
        s.running.remove(r)
        s._preempt_request(r, None, drop_stale_output=action == "preempt_drop")
        assert r.num_stale_output_tokens == n and r.num_computed_tokens == 0
    before = r.num_computed_tokens
    result = s.update_from_output(plan, runner)
    ignored = action in ("cancel_removed", "cancel_retained", "preempt_drop")
    kept = 0 if ignored else target
    assert r.num_output_tokens == base + kept
    assert tuple(r._output_token_ids[base:]) == original[:kept]
    assert tuple(r._all_token_ids[r.num_prompt_tokens :]) == tuple(r._output_token_ids)
    assert tuple(ids) == (original if ignored else original[:kept])
    assert not r.num_stale_output_tokens
    assert r.num_in_flight_tokens == (n if action == "cancel_removed" else 0)
    rollback = before - r.num_computed_tokens
    assert rollback == (0 if ignored or stale or not raw else n - kept)
    expected_probe = []
    accepted = None
    if kept:
        if drafts:
            accepted = raw - 1
            # Check rejection rollback separately from later stop truncation.
            expected_probe.append(
                ("accepted_drafts", accepted, before if stale else before - (n - raw))
            )
        expected_probe.extend(("post_append", base + i) for i in range(1, kept + 1))
        expected_probe.append(("grammar", kept))
    assert r.probe == expected_probe

    reason = None
    front = abort = packet = None
    order = []
    if kept:
        assert list(result) == [0]
        (out,) = result[0].outputs
        assert out.new_token_ids is ids
        reason = out.finish_reason
        expected = (
            Finish.ERROR
            if action == "grammar_error"
            else Finish.STOP
            if eos
            else Finish.LENGTH
            if length
            else None
        )
        assert reason is expected
        if reason is not None:
            assert r.is_finished() and KEY not in s.requests
        assert out.num_nans_in_logits == nans
        if reason is not Finish.ERROR or trim is not None:
            front, abort, order, packet = frontend(out, base, trim, gone, final_only)
            assert tuple(out.new_token_ids) == original[:kept]
    else:
        assert result == {}
    return {
        "raw": raw,
        "accepted_drafts": accepted,
        "checked": sum(op == "post_append" for op, *_ in r.probe),
        "scheduler_width": kept,
        "computed_rollback_after_entry": rollback,
        "status": r.status.name,
        "engine_reason": str(reason) if reason is not None else None,
        "frontend_width": front,
        "frontend_abort": abort,
        "frontend_calls": order,
        "queue_width": packet.width if packet else None,
        "queue_reason": str(packet.reason) if packet and packet.reason is not None else None,
        "num_nans_in_logits": out.num_nans_in_logits if kept else None,
        "string_matched": trim is not None and not gone and front is not None,
    }


def examples():
    cases = {
        "single": (1, {"drafts": 0}),
        "full": (6, {}),
        "partial": (4, {}),
        "eos": (6, {"eos": 3}),
        "length": (4, {"length": 2}),
        "empty": (0, {"drafts": 0}),
        "cancel_removed": (6, {"action": "cancel_removed"}),
        "cancel_retained": (6, {"action": "cancel_retained"}),
        "preempt_drop": (4, {"action": "preempt_drop"}),
        "preempt_deliver": (4, {"action": "preempt_deliver", "eos": 2}),
        "grammar_error": (6, {"eos": 3, "action": "grammar_error"}),
        "string": (6, {"trim": 2}),
        "two_cuts": (6, {"length": 4, "trim": 2}),
        "frontend_gone": (6, {"gone": True}),
        "final_only_open": (6, {"final_only": True}),
    }
    return {
        name: step(create(prompt=1 if raw else 2), raw, **kw) for name, (raw, kw) in cases.items()
    }


def sweep():
    counts = Counter()
    for raw in range(1, 7):
        for action in ("normal", "preempt_deliver", "preempt_drop"):
            for stop in ("eos", "length"):
                for pos in range(1, raw + 1):
                    step(create(), raw, action=action, **{stop: pos})
                    counts[action + "_" + stop] += 1
        for keep in range(1, raw):
            step(create(), raw, trim=keep)
            counts["string"] += 1
    return dict(counts)


@dataclass(frozen=True)
class Row:
    ordinal: int
    raw: int
    sched: int
    front: int
    offset: int
    outcome: str


def account(rows, expected_steps, usage):
    """Toy reconciliation for one complete non-resumable generation. No clock."""

    def require(ok):
        if not ok:
            raise ValueError("incomplete or inconsistent group trace")

    require(type(expected_steps) is int and len(rows) == expected_steps > 0)
    require(type(usage) is int and usage > 0)
    widths = []
    offset = 0
    for i, row in enumerate(rows, 1):
        require(
            all(
                type(v) is int and v >= 0
                for v in (row.ordinal, row.raw, row.sched, row.front, row.offset)
            )
        )
        require(
            row.ordinal == i and row.offset == offset and row.front <= row.sched <= row.raw <= 6
        )
        if i == expected_steps:
            require(row.outcome in ("stop", "length", "string"))
        else:
            require(row.outcome in ("empty", "stale_drop", "emit"))
        if row.outcome == "empty":
            require(row.raw == 0)
        elif row.outcome == "stale_drop":
            require(row.sched == 0)
        else:
            require(row.front > 0)
            if row.outcome != "string":
                require(row.front == row.sched)
            if row.outcome == "emit":
                require(row.raw == row.sched)
            widths.append(row.front)
            offset += row.front
    require(usage == offset)
    return {
        "widths": widths,
        "tokens": offset,
        "nonempty_groups": len(widths),
        "between_group_boundaries": len(widths) - 1,
        "inside_groups": offset - len(widths),
    }


def classify(h):
    """One observed nonempty text group in the synthetic DELTA/interval=1 fixture."""
    source = h["engine_reason"]
    output = h["queue_reason"]
    nans = h["num_nans_in_logits"]
    if source not in (None, "stop", "length") or type(nans) is not int or nans != 0:
        raise ValueError("unsuccessful engine output")
    raw, sched, width, packet = (
        h[k] for k in ("raw", "scheduler_width", "frontend_width", "queue_width")
    )
    if (
        not all(type(n) is int for n in (raw, sched, width, packet))
        or not 0 < packet == width <= sched <= raw <= 6
    ):
        raise ValueError("unobserved or inconsistent group")
    if source is None and raw != sched:
        raise ValueError("unexplained scheduler cut")
    if h["string_matched"] is True and output == "stop":
        return "string"
    if h["string_matched"] is not False or output != source or width != sched:
        raise ValueError("inconsistent finishes")
    return source or "emit"


def sequence():
    pair = create(prompt=2)
    # Same Request object. One synthetic prefill with no output, then 3 decode groups.
    history = [
        step(pair, 0, drafts=0),
        step(pair, 1, drafts=0),
        step(pair, 6),
        step(pair, 4, length=2),
    ]
    assert pair[0].num_output_tokens == 9 and pair[0].status == Status.FINISHED_LENGTH_CAPPED
    assert pair[0].num_computed_tokens == pair[0].num_tokens - 1
    rows = []
    offset = 0
    for i, h in enumerate(history, 1):
        front = h["frontend_width"]
        if front is None:
            assert h["raw"] == h["scheduler_width"] == 0
            front = 0
        if front:
            assert h["queue_width"] == front and h["queue_reason"] == h["engine_reason"]
        outcome = classify(h) if front else "empty"
        rows.append(Row(i, h["raw"], h["scheduler_width"], front, offset, outcome))
        offset += front
    counts = account(rows, 4, 9)
    assert counts["widths"] == [1, 6, 2]
    assert counts["between_group_boundaries"] == 2 and counts["inside_groups"] == 6
    # Extra counter-only fixtures (no claims about actual scheduler reachability).
    extra = [Row(1, 4, 0, 0, 0, "stale_drop"), Row(2, 6, 6, 2, 0, "string")]
    assert account(extra, 2, 2)["widths"] == [2]
    assert account([Row(1, 6, 3, 3, 0, "stop")], 1, 3)["widths"] == [3]
    bad = {
        "missing_empty": (rows[1:], 4, 9),
        "duplicate": (rows[:2] + [rows[1]] + rows[3:], 4, 9),
        "order": ([rows[0], rows[2], rows[1], rows[3]], 4, 9),
        "gap": (rows[:-1] + [replace(rows[-1], ordinal=5)], 4, 9),
        "offset": (rows[:-1] + [replace(rows[-1], offset=6)], 4, 9),
        "usage": (rows, 4, 11),
        "not_terminal": (rows[:-1], 3, 7),
        "after_end": ([rows[0], replace(rows[1], outcome="stop")] + rows[2:], 4, 9),
        "abort": (rows[:-1] + [replace(rows[-1], outcome="abort")], 4, 9),
        "error": (rows[:-1] + [replace(rows[-1], outcome="error")], 4, 9),
        "excess": (rows[:-1] + [replace(rows[-1], front=3)], 4, 10),
        "unexplained_trim": (rows[:-1] + [replace(rows[-1], front=1)], 4, 8),
        "false_drop": ([replace(extra[0], sched=1), extra[1]], 2, 2),
        "bool_as_count": (rows[:-1] + [replace(rows[-1], front=True)], 4, 8),
    }
    for name, args in bad.items():
        try:
            account(*args)
        except ValueError:
            continue
        raise AssertionError(name)
    return {"sequence": [vars(r) for r in rows], "totals": counts, "rejected": sorted(bad)}


def check_boundaries(cases):
    # Force overlapping branch conditions. This does not model which strings a
    # deployed tokenizer can match on an erroneous request.
    cases["masked_error"] = step(create(), 6, action="grammar_error", eos=3, trim=2)
    cases["corrupt"] = step(create(), 6, length=4, trim=2, nans=1)
    for name, engine, front, outcome, width in (
        ("string", None, "stop", "string", 2),
        ("two_cuts", "length", "stop", "string", 2),
        ("eos", "stop", "stop", "stop", 3),
        ("length", "length", "length", "length", 2),
    ):
        h = cases[name]
        row = Row(1, h["raw"], h["scheduler_width"], h["frontend_width"], 0, classify(h))
        assert (h["engine_reason"], h["queue_reason"], row.outcome) == (engine, front, outcome)
        assert account([row], 1, h["queue_width"])["widths"] == [width]
    for name in ("masked_error", "corrupt", "grammar_error", "frontend_gone", "final_only_open"):
        h = cases[name]
        if name in ("masked_error", "corrupt"):
            assert h["queue_reason"] == "stop" and h["queue_width"] == 2
        try:
            classify(h)
        except ValueError:
            continue
        raise AssertionError(name)


def delta_packets():
    """Same retained token IDs, different emission boundaries. No queue timing."""

    def emit(interval):
        state = State()
        ids = []
        state.__dict__.update(
            output_kind="delta",
            stream_interval=interval,
            sent_tokens_offset=0,
            external_req_id=KEY,
            parent_req=None,
            detokenizer=NS(num_output_tokens=lambda: len(ids), output_token_ids=ids),
            _new_completion_output=lambda new, finish, stop: list(new),
            _new_request_output=lambda key, outputs, *a, **kw: outputs[0],
        )
        packets = []
        for new, finish in [([1], None), ([2, 3], None), ([4, 5], None), ([6], Finish.LENGTH)]:
            ids.extend(new)
            packet = state.make_request_output(new, None, finish, None, None, None)
            if packet is not None:
                packets.append(packet)
        assert [token for packet in packets for token in packet] == ids
        return [len(group) for group in packets]

    direct, buffered = emit(1), emit(4)
    assert direct == [1, 2, 2, 1] and buffered == [1, 4, 1]
    return {"interval_1": direct, "interval_4": buffered}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path, help="directory containing the pinned v1 tree")
    load_snapshot(parser.parse_args().source_root)
    cases = examples()
    data = {
        "scope": "synthetic only, fixture stop and detokenizer, no clocks",
        "examples": cases,
        "sweep": sweep(),
        "reconciliation": sequence(),
    }
    assert len(cases) == 15 and sum(data["sweep"].values()) == 141
    check_boundaries(cases)
    data["delta_packets"] = delta_packets()
    data["two_pending"] = {"drop": two_pending(True), "deliver": two_pending(False)}
    assert not any(
        mod.split(".")[0] in ("vllm", "torch", "numpy", "transformers") for mod in sys.modules
    )
    print(json.dumps(data, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
