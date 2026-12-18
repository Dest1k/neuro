"""STEPCAPTURE1. One synthetic generation and one row per call, memory only."""

import argparse
import json
import sys
import time
from collections import namedtuple
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_finalstep as b

Engine = namedtuple(
    "Engine", "step event m s returned_width reason ns nan_source nan_input nan_prior nan_output"
)
Front = namedtuple(
    "Front", "step event seen f original final matched ns nan_output requested_abort"
)


def engine(log, step, scheduler, plan, runner, clock=time.monotonic_ns):
    """No clock on token iteration. Keep only scalar evidence, not the list."""
    (key,) = plan.num_scheduled_tokens
    req = scheduler.requests.get(key)
    prior = req.num_nans_in_logits if req is not None else None
    stale_drop = req and req.num_stale_output_tokens > 0 and req.drop_stale_output
    counts = runner.num_nans_in_logits
    mode = "no_map" if counts is None else "absent" if key not in counts else "present"
    fresh = counts[key] if mode == "present" else None
    ids = runner.sampled_token_ids
    # r43 can skip a cancelled or dropped request before looking up its row.
    # A missing row is not a measured zero. Leave live lookup errors to r43,
    # after its own in-flight counters have been updated.
    index = runner.req_id_to_index.get(key)
    m = None
    if type(index) is int and index >= 0:
        if not ids:
            m = 0
        elif index < len(ids):
            m = len(ids[index])
    try:
        result = scheduler.update_from_output(plan, runner)
    except BaseException:
        log.append(Engine(step, "exception", m, None, None, None, None, mode, fresh, prior, None))
        raise
    items = ()
    if result:
        batch = result.get(req.client_index) if req is not None else None
        items = getattr(batch, "outputs", ())  # May contain only scheduler stats.
    if items:
        (out,) = items
        width = len(out.new_token_ids)
        tick = clock() if width else None
        reason = out.finish_reason
        if reason is b.Finish.ERROR:
            event = "error"
        elif reason is b.Finish.ABORT:
            event = "abort"
        elif out.request_id != key or m is None:
            event = "unbound"
        else:
            event = "group" if width else "empty_output"
        wire = out.num_nans_in_logits
    else:
        width = reason = tick = wire = None
        if req is None:
            event = "absent_request"
        elif req.is_finished():
            event = "finished"
        elif stale_drop:
            event = "stale_drop"
        else:
            event = "empty" if m == 0 else "no_output"
    s = width if event == "group" else None
    log.append(Engine(step, event, m, s, width, reason, tick, mode, fresh, prior, wire))
    return result


def load_snapshot(root):
    """Use only the four hash-checked files and method definitions from FINALSTEP1."""
    global ObservedProcessor, ObservedState
    b.load_snapshot(root)

    class ObservedProcessor(b.Processor):
        @staticmethod
        def _trim_surplus_tokens(state, out, before):
            b.Processor._trim_surplus_tokens(state, out, before)
            # A stop string can match without removing any positions.
            state.matched = True

    class ObservedState(b.State):
        def make_request_output(self, ids, pool, finish, stop, kv, ec, error=None):
            # One reading after the last cut and logprobs, before packing.
            tick = self.clock()
            width = len(ids)
            packet = super().make_request_output(ids, pool, finish, stop, kv, ec, error=error)
            self.pending = (tick, width, finish, self.matched, packet is not None)
            return packet


def processor(log, step, proc, outputs):
    (out,) = outputs
    original = out.finish_reason
    wire = out.num_nans_in_logits
    state = proc.request_states.get(out.request_id)
    if state is not None:
        state.pending = None
        state.matched = False
    seen = len(out.new_token_ids)
    try:
        result = proc.process_outputs(outputs)
    except BaseException:
        if state is not None:
            state.pending = None
        log.append(Front(step, "exception", seen, None, original, None, None, None, wire, None))
        raise
    pending = state.pending if state is not None else None
    if pending is None:
        tick = width = final = matched = None
        event = "gone" if state is None else "no_group"
    else:
        state.pending = None
        tick, width, final, matched, packed = pending
        event = "group" if width else "zero"
        if not packed:
            event = "suppressed"
    # A direct queue rejection bypasses packing. An error can also be
    # obscured by a later STOP. Keep the original result in both cases.
    if state is not None:
        if original is b.Finish.ERROR or out.error is not None:
            event = "source_error"
        elif original is b.Finish.ABORT:
            event = "source_abort"
    log.append(
        Front(
            step,
            event,
            seen,
            width,
            original,
            final,
            matched,
            tick,
            wire,
            bool(result.reqs_to_abort),
        )
    )
    return result


class Cancelled(BaseException):
    pass


def scheduler_inputs(m=6, *, pair=None, action="", length=None, eos=None, nan=0, unmapped=False):
    r, s = pair if pair is not None else b.create(prompt=1 if m else 2)
    assert r.status == b.Status.RUNNING and s.requests[b.KEY] is r
    old = r.num_output_tokens
    ids = list(range(old + 1, old + m + 1))
    if eos is not None:
        ids[eos - 1] = b.EOS
    r.limit = old + length if length is not None else None
    r.probe = []

    def accept(req, values):
        req.probe.append(("grammar", len(values)))
        return action != "error"

    def fail_late(*args, **kwargs):
        raise RuntimeError("after_output")

    r.spec_decode_metrics = NS(observe=lambda **kv: r.probe.append(("drafts", kv["num_accepted"])))
    s.structured_output_manager = NS(accept_tokens=accept)
    if action == "raise_engine":
        s.make_stats = fail_late
    n = 6 if m > 1 else 1
    plan, runner = b.inputs(ids, n - 1, nan)
    if unmapped:
        runner.req_id_to_index.clear()
    if nan is None or nan == "missing":
        runner.num_nans_in_logits = None if nan is None else {}
    if action == "stats_only":
        s.make_stats = lambda *a, **kw: NS()
        runner.sampled_token_ids = []
    r.num_computed_tokens += n
    r.num_in_flight_tokens += n
    if action in ("cancel_removed", "cancel_held"):
        if action == "cancel_held":
            s._connector_finished = lambda request: (True, None)
        assert s.finish_requests([b.KEY], b.Status.FINISHED_ABORTED) == [r]
    if action in ("drop", "deliver"):
        s.running.remove(r)
        s._preempt_request(r, None, drop_stale_output=action == "drop")
    return (s, plan, runner), r


def processor_inputs(out, observed, *, keep=None, action="", previous=0, clock=time.monotonic_ns):
    # Separate mutable list at the frontend, prepared outside any measured block.
    item = deepcopy(out)
    item.error = getattr(item, "error", None)
    if action == "reject":
        item.error = NS(to_exception=lambda: RuntimeError("synthetic rejection"))
    item.finished = item.finish_reason is not None
    calls, packets = [], []
    count = previous

    def update(ids, stopped):
        nonlocal count
        calls.append(("detokenize", len(ids), stopped))
        count += len(ids) if keep is None else keep
        return None if keep is None else "fixture"

    def build(ids, reason, stop):
        calls.append(("make", len(ids), reason))
        return NS(ids=ids, reason=reason, stop=stop)

    def put(packet):
        if isinstance(packet, BaseException):
            calls.append(("reject", type(packet).__name__, packet.args))
            return
        calls.append(("put", len(packet.ids)))
        packets.append(packet)
        if action == "late_cancel":
            raise Cancelled("after_put")
        if action == "late_raise":
            raise RuntimeError("after_put")

    def after_trim(output):
        calls.append(("logprobs", len(output.new_token_ids)))
        if action == "early_raise":
            raise RuntimeError("after_trim")

    p = ObservedProcessor() if observed else b.Processor()
    state = ObservedState() if observed else b.State()
    if observed:
        state.clock = clock
    state.__dict__.update(
        output_kind="final" if action == "final_only" else "delta",
        stream_interval=1,
        external_req_id=b.KEY,
        parent_req=None,
        _new_completion_output=build,
        _new_request_output=lambda key, outputs, *a, **kw: outputs[0],
        detokenizer=NS(num_output_tokens=lambda: count, update=update),
        logprobs_processor=NS(update_from_output=after_trim),
        is_prefilling=False,
        streaming_input=False,
        queue=NS(put=put),
    )
    p.request_states = {} if action == "gone" else {b.KEY: state}
    p._update_stats_from_output = lambda _, o, *args: calls.append(("stats", len(o.new_token_ids)))
    p._finish_request = lambda *_: calls.append(("finish",))
    p._update_stats_from_finished = lambda _, reason, *args: calls.append(("done", reason))
    p.tracing_enabled = False
    return (p, [item]), (calls, packets, state)


def run(observed, step=1, pair=None, keep=None, front="", clock=time.monotonic_ns, **options):
    left, right = [], []
    args, r = scheduler_inputs(pair=pair, **options)
    s, plan, runner = args
    before = r.num_output_tokens
    exc = result = out = None
    try:
        result = (
            engine(left, step, *args, clock=clock)
            if observed
            else s.update_from_output(plan, runner)
        )
    except (RuntimeError, Cancelled, KeyError) as error:
        exc = (type(error).__name__, error.args)
    if result and getattr(result[0], "outputs", ()):
        (out,) = result[0].outputs
    eng = (
        tuple(r.probe),
        r.status,
        tuple(r._output_token_ids),
        tuple(r._all_token_ids),
        r.num_in_flight_tokens,
        r.num_computed_tokens,
        r.num_stale_output_tokens,
        r.num_nans_in_logits,
        b.KEY in s.requests,
        bool(s.running),
        bool(s.finished_req_ids),
        bool(result),
        tuple(runner.sampled_token_ids[0]) if runner.sampled_token_ids else (),
        exc,
        None
        if not out
        else (
            tuple(out.new_token_ids),
            out.finish_reason,
            out.stop_reason,
            out.num_nans_in_logits,
            out.new_token_ids is runner.sampled_token_ids[0],
        ),
    )
    obs = None
    if out:
        args, (calls, packets, state) = processor_inputs(
            out, observed, keep=keep, action=front, previous=before, clock=clock
        )
        proc, batch = args
        response = exc = None
        try:
            response = processor(right, step, *args) if observed else proc.process_outputs(batch)
        except (RuntimeError, Cancelled) as error:
            exc = (type(error).__name__, error.args)
        if observed:
            assert getattr(state, "pending", None) is None
        obs = (
            tuple(calls),
            [(tuple(pkt.ids), pkt.reason, pkt.stop) for pkt in packets],
            tuple(batch[0].new_token_ids),
            tuple(out.new_token_ids),
            state.detokenizer.num_output_tokens(),
            exc,
            response,
        )
    return (eng, obs), left, right


def compare(name, *, pairs=(None, None), step=1, **options):
    plain, noleft, noright = run(False, step, pairs[0], **options)
    assert not noleft and not noright
    ticks = []

    # Count the actual monotonic reads, never replace their values.
    def counted():
        t = time.monotonic_ns()
        ticks.append(t)
        return t

    watched, left, right = run(True, step, pairs[1], clock=counted, **options)
    assert plain == watched, name
    (e,) = left
    f = right[0] if right else None
    assert len(right) == int(watched[1] is not None)
    assert e.m == (None if options.get("unmapped") else options.get("m", 6)) and e.step == step
    assert e.returned_width == (len(watched[0][-1][0]) if watched[0][-1] else None)
    if f:
        assert f.seen == e.returned_width and f.original is e.reason and f.step == step
        assert f.nan_output == e.nan_output
    late = options.get("front") in ("late_cancel", "late_raise")
    marks = [record.ns for record in (e, f) if record and record.ns is not None]
    assert len(ticks) == len(marks) + int(late)
    assert all(type(t) is int and t > 0 for t in ticks)
    assert ticks[: len(marks)] == marks
    assert (e.ns is not None) == bool(e.returned_width)
    assert e.s == (e.returned_width if e.event == "group" else None)
    if f:
        assert (f.ns is not None) == (f.f is not None)
    return e, f, watched, len(ticks)


def rejection():
    item = NS(
        request_id=b.KEY, new_token_ids=[], finish_reason=b.Finish.ERROR, num_nans_in_logits=0
    )
    effects = []
    log = []
    for observed in (False, True):
        (proc, batch), (calls, packets, state) = processor_inputs(item, observed, action="reject")
        response = processor(log, 1, proc, batch) if observed else proc.process_outputs(batch)
        assert not packets and not getattr(state, "pending", None)
        effects.append((calls, response))
    assert effects[0] == effects[1]
    assert effects[0][0] == [("reject", "RuntimeError", ("synthetic rejection",)), ("finish",)]
    (row,) = log
    assert row.event == "source_error" and row.original is b.Finish.ERROR
    assert row.f is row.ns is row.matched is row.final is None
    return row


def checks(raw):
    scenarios = {
        "single": {"m": 1},
        "group": {},
        "partial": {"m": 4},
        "eos": {"eos": 3},
        "length": {"length": 4},
        "string": {"keep": 2},
        "both": {"length": 4, "keep": 2},
        "same_stop": {"eos": 4, "keep": 4},
        "same_width": {"keep": 6},
        "zero_f": {"keep": 0},
        "empty": {"m": 0},
        "stats_only": {"m": 0, "action": "stats_only"},
        "stale_drop": {"action": "drop"},
        "stale_delivery": {"action": "deliver", "eos": 2},
        "removed": {"action": "cancel_removed"},
        "held": {"action": "cancel_held"},
        "missing": {"front": "gone"},
        "final_only": {"front": "final_only"},
        "engine_error": {"action": "error"},
        "masked_error": {"action": "error", "keep": 2},
        "engine_throw": {"length": 4, "action": "raise_engine"},
        "early": {"keep": 2, "front": "early_raise"},
        "late": {"keep": 2, "front": "late_raise"},
        "interrupted": {"keep": 2, "front": "late_cancel"},
        "unmapped_gone": {"action": "cancel_removed", "unmapped": True},
        "unmapped_held": {"action": "cancel_held", "unmapped": True},
        "unmapped_drop": {"action": "drop", "unmapped": True},
        "unmapped_live": {"unmapped": True},
        "no_map": {"nan": None},
        "absent_key": {"nan": "missing"},
        "positive": {"nan": 3},
    }
    rows = {name: compare(name, **options) for name, options in scenarios.items()}
    for name, why in {
        "empty": "empty",
        "stats_only": "empty",
        "stale_drop": "stale_drop",
        "removed": "absent_request",
        "held": "finished",
        "engine_throw": "exception",
        "unmapped_gone": "absent_request",
        "unmapped_held": "finished",
        "unmapped_drop": "stale_drop",
        "unmapped_live": "exception",
    }.items():
        e, f, state, n = rows[name]
        assert e.event == why and e.s is None and f is None and n == 0
    for name in ("unmapped_held", "unmapped_drop", "unmapped_live"):
        assert rows[name][2][0][4] == 0  # In-flight count is decremented even on KeyError.
    assert rows["unmapped_drop"][2][0][6] == 0
    assert rows["unmapped_live"][2][0][-2] == ("KeyError", (b.KEY,))
    assert rows["engine_throw"][2][0][-2] == ("RuntimeError", ("after_output",))
    assert len(rows["engine_throw"][2][0][-3]) == 4  # mutation already occurred
    for name, opts in scenarios.items():
        e, f, state, n = rows[name]
        if f and f.f is not None:
            assert f.matched is ("keep" in opts)
            assert f.f == opts.get("keep", e.returned_width)
            assert f.final is (b.Finish.STOP if f.matched else e.reason)
            assert f.requested_abort == (f.matched and e.reason is None)
            assert n == 2
    for name in ("early", "late", "interrupted"):
        _, f, state, n = rows[name]
        assert f.event == "exception" and f.f is None and f.ns is None
        assert len(state[1][1]) == int(name != "early")
        assert state[1][-2][0] == ("Cancelled" if name == "interrupted" else "RuntimeError")
    assert rows["missing"][1].event == "gone" and not rows["missing"][2][1][0]
    assert rows["final_only"][1].event == "suppressed"
    assert rows["final_only"][1].f == 6 and not rows["final_only"][2][1][1]
    assert rows["stale_delivery"][0].s == 2
    assert rows["zero_f"][1].event == "zero"
    assert rows["eos"][1].matched is False and rows["same_stop"][1].matched is True
    assert rows["both"][1].original is b.Finish.LENGTH and rows["both"][1].final is b.Finish.STOP
    for case in ("masked_error", "engine_error"):
        e, f, _, _ = rows[case]
        assert (
            e.event == "error"
            and e.s is None
            and f.event == "source_error"
            and f.original is b.Finish.ERROR
        )
    assert rows["masked_error"][1].final is b.Finish.STOP
    # Same Request across steps, independent fresh objects for the two arms.
    pairs = (b.create(prompt=2), b.create(prompt=2))
    seq = [
        (0, 7, "present", 0, None),
        (1, None, "no_map", 7, 7),
        (6, "missing", "absent", 7, 7),
        (4, 0, "present", 7, 0),
        (6, 3, "present", 0, 3),
        (6, None, "no_map", 3, 3),
    ]
    for i, (m, value, mode, prior, wire) in enumerate(seq, 1):
        name = "carry_" + str(i)
        rows[name] = compare(
            name, pairs=pairs, step=i, m=m, nan=value, length=2 if i == len(seq) else None
        )
        e = rows[name][0]
        assert (e.nan_source, e.nan_prior, e.nan_output) == (mode, prior, wire)
        assert e.nan_input == (value if mode == "present" else None)
    for name in ("no_map", "absent_key", "group"):
        assert rows[name][0].nan_output == 0
    assert rows["positive"][0].nan_input == rows["positive"][0].nan_output == 3

    def project(row):
        if row is None:
            return None
        fields = row._asdict()
        for k in ("reason", "original", "final"):
            if fields.get(k) is not None:
                fields[k] = str(fields[k])
        if not raw:
            fields["marked"] = fields.pop("ns") is not None
        return fields

    return {
        "rejected_on_arrival": project(rejection()),
        "paired_transitions": len(rows) + 1,
        "clock_reads": sum(row[3] for row in rows.values()),
        "engine": {k: project(v[0]) for k, v in rows.items()},
        "processor": {k: project(v[1]) for k, v in rows.items() if v[1] is not None},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source_root", type=Path, help="local directory containing the pinned v1 tree"
    )
    parser.add_argument("--raw", action="store_true", help="retain real local group readings")
    args = parser.parse_args()
    load_snapshot(args.source_root)
    data = checks(args.raw)
    assert not any(
        mod.split(".")[0] in ("vllm", "torch", "numpy", "transformers") for mod in sys.modules
    )
    print(json.dumps(data, sort_keys=True, indent=2))
