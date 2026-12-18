"""Offline provenance check at the collection boundary. No qualification or clock conversion."""

import json
from hashlib import sha256

if __package__:
    from .bench_vllm_residual import request_binding
    from .fleet_qualification import _check_client_order
    from .fleet_server_evidence import (
        _fields,
        _identifier,
        _uint,
        _unique,
        calls_sha256,
    )
    from .inference_vram.tp_vram import _Rejected, _uuid
else:
    from bench_vllm_residual import request_binding
    from fleet_qualification import _check_client_order
    from fleet_server_evidence import _fields, _identifier, _uint, _unique, calls_sha256
    from inference_vram.tp_vram import _Rejected, _uuid

# Projection for ONE controlled stream. These are source events, not inferred stages.
FIELDS = {
    "gate": "request_in_ns publish_start_ns inhibit_published_ns",
    "client": "start_ns post_begin_ns post_return_ns first_ns",
    "gateway": "received_ns",
    "controller": "admitted_ns",
    "engine": "accepted_ns",
}

READERS = {
    role: ("perf_counter_ns" if role in ("gate", "client") else "monotonic_ns")
    for role in FIELDS
}


def _need(ok):
    if not ok:
        raise ValueError("incomparable")


def freeze(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def pinned(raw, digest):
    _need(type(digest) is str and type(raw) is bytes and 0 < len(raw) <= 2**20)
    _need(sha256(raw).hexdigest() == digest)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def identity(observed, expected, domain, role):
    # Normalized, independent producer sightings, not a local collector's own clock.
    _fields(observed, "domain process reader implementation unit")
    _need(
        freeze(observed) == freeze(expected)
        and freeze(observed["domain"]) == freeze(domain)
    )
    proc = observed["process"]
    _fields(proc, "host_pid pid_ns start_ticks incarnation")
    for key in ("host_pid", "pid_ns", "start_ticks"):
        _need(_uint(proc[key]) > 0)
    _identifier(proc["incarnation"])
    _need(
        observed["reader"] == READERS[role]
        and observed["implementation"] == "clock_gettime(CLOCK_MONOTONIC)"
        and observed["unit"] == "ns"
    )


def _check_first_event(row):
    # A single SSE frame can contain reasoning and text. Their counts may
    # overlap. Neither SSE timestamps nor these counts are token commits.
    chunks = row["chunk_ns"]
    _need(type(chunks) is list and _uint(row["chunks"]) == len(chunks) >= 2)
    _need(row["first_ns"] == chunks[0] and row["last_ns"] == chunks[-1])
    _need(all(_uint(t) >= row["first_ns"] for t in chunks) and chunks == sorted(chunks))
    starts = []
    total = 0
    for part in ("reasoning", "content"):
        count = _uint(row[part + "_chunks"])
        stamp = row[part + "_first_ns"]
        _need((count == 0) == (stamp is None))
        if count:
            _need(_uint(stamp) in chunks and count <= len(chunks) - chunks.index(stamp))
            starts.append(stamp)
            total += count
    _need(chunks[0] in starts and total >= len(chunks))


def collect(report, plan_bytes, plan_pin, capture_bytes, capture_pin):
    """Check one controlled attempt against the completed, unchanged window.

    Inputs are private, normalized projections from an independent observer.
    Trust in the pins and continuity evidence must come from outside report.
    No clock adjustments, synthetic token times, or admission decisions.
    """
    try:
        p = pinned(plan_bytes, plan_pin)
        d = pinned(capture_bytes, capture_pin)
        _fields(p, "group stream domain sources request_ids")
        _fields(d, "plan_sha256 calls_sha256 proxy control engine witnesses")
        _need(d["plan_sha256"] == plan_pin)
        group, stream, domain = p["group"], p["stream"], p["domain"]
        _fields(group, "source_id run group_id index epoch request_ids")
        _fields(stream, "slot attempt request_id")
        _fields(domain, "kernel boot ns_dev ns_inode monotonic_offset_ns")
        for label in (
            group["source_id"],
            group["run"],
            group["group_id"],
            stream["attempt"],
            domain["kernel"],
        ):
            _identifier(label)
        _need(type(domain["boot"]) is str and _uuid(domain["boot"]) == domain["boot"])
        _need(_uint(domain["ns_dev"]) > 0 and _uint(domain["ns_inode"]) > 0)
        # Match the attested reference exactly, including the signed offset. No rebasing.
        off = domain["monotonic_offset_ns"]
        _need(type(off) is int and -(2**63) <= off < 2**63)
        _need(4 <= _uint(group["index"]) <= 6 and _uint(group["epoch"]) > 0)
        # Group 6 is a pair. The sibling, warm-up, control and post-check
        # must all belong to the same ten-attempt plan. Never pin a prefix.
        _need(report["finished"] is True)
        _check_client_order(report)
        calls = report["calls"]
        _need(d["calls_sha256"] == calls_sha256(calls))
        _need(request_binding(calls) == "client_echo")
        _need(
            [row["request_id"] for call in calls for row in call["batch"]]
            == p["request_ids"]
        )
        call = calls[group["index"]]
        drain = report["drains"][group["index"] - 4]
        batch = call["batch"]
        _need(group["epoch"] == drain["epoch"])
        _need([item["request_id"] for item in batch] == group["request_ids"])
        row = batch[_uint(stream["slot"])]
        proxy, control, engine = d["proxy"], d["control"], d["engine"]
        _fields(proxy, "request_id engine_id control_id received_ns")
        _fields(control, "control_id admitted_ns")
        _fields(engine, "request_id engine_id accepted_ns")
        _need(
            stream["request_id"]
            == row["request_id"]
            == proxy["request_id"]
            == engine["request_id"]
        )
        # The private gateway projection also carries the independent controller UUID.
        _need(_identifier(proxy["engine_id"]) == engine["engine_id"])
        _need(
            type(proxy["control_id"]) is str
            and _uuid(proxy["control_id"])
            == proxy["control_id"]
            == control["control_id"]
        )
        sources, seen = p["sources"], d["witnesses"]
        for obj in (sources, seen):
            _fields(obj, " ".join(FIELDS))
        records = {
            "gate": drain,
            "client": row,
            "gateway": proxy,
            "controller": control,
            "engine": engine,
        }
        processes = {}
        incarnations = {}
        for role, fields in FIELDS.items():
            w = seen[role]
            _fields(w, "role group stream before after continuous record_sha256")
            _need(w["role"] == role and w["continuous"] is True)
            _need(freeze(w["group"]) == freeze(group))
            # The gate publishes once per group. No fake per-request publication.
            _need(freeze(w["stream"]) == freeze(None if role == "gate" else stream))
            for side in ("before", "after"):
                identity(w[side], sources[role], domain, role)
            proc = sources[role]["process"]
            _need(processes.setdefault(proc["host_pid"], proc) == proc)
            _need(incarnations.setdefault(proc["incarnation"], proc) == proc)
            _need(w["record_sha256"] == sha256(freeze(records[role])).hexdigest())
            for key in fields.split():
                _uint(records[role][key])

        # No subtraction before evidence and causal partial order have both passed.
        entry, begin, held = (drain[k] for k in FIELDS["gate"].split())
        start, post, returned, first = (row[k] for k in FIELDS["client"].split())
        received, admitted, accepted = (
            proxy["received_ns"],
            control["admitted_ns"],
            engine["accepted_ns"],
        )
        _need(
            entry
            <= begin
            <= held
            <= call["dispatch_ns"]
            <= call["callback_ns"]
            <= start
            <= post
            <= returned
            <= first
        )
        # Request completion is a controller boundary, not a drain ACK.
        _need(max(r["done_ns"] for r in batch) <= _uint(drain["request_end_ns"]))
        for member in batch:
            _check_first_event(member)
        _need(post <= received <= admitted <= accepted <= first)
        return {
            "status": "comparable",
            "entry_to_first_ns": first - entry,
            "entry_ttft_ms": (first - entry) / 1e6,
            "client_to_first_ns": first - start,
            "entry_to_publish_end_ns": held - entry,
            "publish_end_to_dispatch_ns": call["dispatch_ns"] - held,
            "dispatch_to_callback_ns": call["callback_ns"] - call["dispatch_ns"],
            "callback_to_start_ns": start - call["callback_ns"],
            "publish_end_to_start_ns": start - held,
            "start_to_post_ns": post - start,
            "post_to_gateway_ns": received - post,
            "gateway_to_admit_ns": admitted - received,
            "admit_to_engine_ns": accepted - admitted,
            "engine_to_client_first_ns": first - accepted,
        }
    except (
        _Rejected,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        return {"status": "incomparable"}
