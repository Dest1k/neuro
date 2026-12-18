"""Bind observed IDs across a complete offline window before checking timing."""

import json
from hashlib import sha256
from uuid import UUID

if __package__:
    from . import fleet_timebase
    from .bench_vllm_residual import _valid_request_id, request_binding
    from .fleet_qualification import _arms
    from .fleet_server_evidence import (
        _fields,
        _identifier,
        _uint,
        _unique,
        calls_sha256,
    )
else:
    import fleet_timebase
    from bench_vllm_residual import _valid_request_id, request_binding
    from fleet_qualification import _arms
    from fleet_server_evidence import _fields, _identifier, _uint, _unique, calls_sha256

_INVALID = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    RecursionError,
    OverflowError,
)


# The first field of each relation is its observed key. No global attempt
# annotation in the controller or scheduler: neither sees the client's ID.
RELATIONS = {
    "client": {"json_sse": "request_id external_id finish"},
    "gateway": {
        "bound": "request_id control_id profile branch",
        "generation_sent": "request_id control_id",
        "closed": "control_id outcome",
    },
    "controller": {"admitted": "control_id"},
    "api": {
        "generate": "request_id selected_id external_id",
        "registered": "external_id engine_id",
    },
    "core": {
        "decoded_add": "external_id engine_id client_index",
        "new_generation": "engine_id client_index abort_immediately resumable",
        "terminal": "engine_id client_index finish",
    },
}


def require(condition):
    if not condition:
        raise ValueError("incomplete identity evidence")


def _read(role, raw, pin, plan):
    require(type(raw) is bytes and 0 < len(raw) <= 262144)
    require(type(pin) is str and sha256(raw).hexdigest() == pin)
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _fields(doc, "complete events")
    schema = RELATIONS[role]
    events = doc["events"]
    require(
        doc["complete"] is True
        and type(events) is list
        and len(events) == 10 * len(schema)
    )
    tables = {name: {} for name in schema}
    for event in events:
        name = event["op"]
        fields = schema[name]
        _fields(event, "source_id run op " + fields)
        require(
            event["run"] == plan["run"] and event["source_id"] == plan["sources"][role]
        )
        key = _identifier(event[fields.split()[0]])
        require(key not in tables[name])
        tables[name][key] = event
    require(all(len(t) == 10 for t in tables.values()))
    return tables


def join(plan, captures, pins, *, report=None):
    """Trusted plan before collection, independent per-source SHA-256 pins after.
    If supplied, check the finished client window including warm-up and post-check.
    Use keys for the join and the plan for slot order. Never emit a partial join.
    """
    try:
        _fields(plan, "run sources attempts")
        _identifier(plan["run"])
        for obj in (plan["sources"], captures, pins):
            _fields(obj, " ".join(RELATIONS))
        require(
            len({_identifier(v) for v in plan["sources"].values()}) == len(RELATIONS)
        )
        attempts = plan["attempts"]
        require(type(attempts) is list and len(attempts) == 10)
        require(len({a["request_id"] for a in attempts}) == 10)
        t = {}
        for role in RELATIONS:
            t.update(_read(role, captures[role], pins[role], plan))

        if report is not None:
            _arms(report)
            calls = report["calls"]
            require(
                report["finished"] is True and request_binding(calls) == "client_echo"
            )
            client = [r for call in calls for r in call["batch"]]
            require(
                [r["request_id"] for r in client] == [a["request_id"] for a in attempts]
            )
            for row in client:
                require(row["request_id_mode"] == "json_sse")
                require(
                    row["finish_reason"] == t["json_sse"][row["request_id"]]["finish"]
                )

        rows = []
        for a in attempts:
            _fields(a, "request_id profile branch")
            rid = a["request_id"]
            require(_valid_request_id(rid))
            bound, sent = t["bound"][rid], t["generation_sent"][rid]
            require(
                a["profile"] == bound["profile"]
                and a["profile"] in ("standard", "extended")
            )
            require(
                a["branch"] == bound["branch"]
                and a["branch"] in ("text", "image", "other")
            )
            ctl = _identifier(bound["control_id"])
            u = UUID(ctl)
            require(u.hex == ctl and u.version == 4 and sent["control_id"] == ctl)
            require(ctl in t["admitted"] and t["closed"][ctl]["outcome"] == "complete")

            echo, gen = t["json_sse"][rid], t["generate"][rid]
            ext = _identifier(gen["external_id"])
            require(gen["selected_id"] == rid and echo["external_id"] == ext)
            # Match the client check on every SSE frame. Two agreeing sources
            # can still point to the other slot. Internal engine IDs stay opaque.
            require(ext == "chatcmpl-" + rid)
            reg, add = t["registered"][ext], t["decoded_add"][ext]
            eid = _identifier(reg["engine_id"])
            require(eid == add["engine_id"])
            accepted, end = t["new_generation"][eid], t["terminal"][eid]
            require(
                accepted["abort_immediately"] is False
                and accepted["resumable"] is False
            )
            require(
                _uint(add["client_index"])
                == _uint(accepted["client_index"])
                == _uint(end["client_index"])
            )
            require(
                end["finish"] == echo["finish"] and end["finish"] in ("stop", "length")
            )
            rows.append({"request_id": rid, "control_id": ctl, "engine_id": eid})

        # Ten distinct keys in every image imply full consumption of all tables.
        # Attempt placement and client grouping belong to the trusted caller.
        for table, field in (
            ("bound", "control_id"),
            ("generate", "external_id"),
            ("registered", "engine_id"),
        ):
            require(len({e[field] for e in t[table].values()}) == 10)
        return {"status": "identity_only", "run": plan["run"], "rows": rows}
    except _INVALID:
        return {"status": "server_evidence_missing"}


def collect_linked(
    report,
    plan_bytes,
    plan_pin,
    capture_bytes,
    capture_pin,
    *,
    identity_plan,
    captures,
    pins,
):
    """Check a TIMEBASE1 stream against independent identities before computing times.

    Both plans and the digests must come from the trusted observer. Pass the
    original bytes on without patching missing fields or resealing a record.
    """
    try:
        projection = join(identity_plan, captures, pins, report=report)
        require(projection["status"] == "identity_only")
        p = fleet_timebase.pinned(plan_bytes, plan_pin)
        d = fleet_timebase.pinned(capture_bytes, capture_pin)
        require(
            d["plan_sha256"] == plan_pin
            and d["calls_sha256"] == calls_sha256(report["calls"])
        )
        require(p["group"]["run"] == projection["run"])
        rows = {r["request_id"]: r for r in projection["rows"]}
        require(p["request_ids"] == list(rows))
        group, stream = p["group"], p["stream"]
        batch = report["calls"][_uint(group["index"])]["batch"]
        require([r["request_id"] for r in batch] == group["request_ids"])
        require(batch[_uint(stream["slot"])]["request_id"] == stream["request_id"])
        selected = rows[stream["request_id"]]
        require(all(d["proxy"][k] == v for k, v in selected.items()))
        require(d["control"]["control_id"] == selected["control_id"])
        require(d["engine"]["request_id"] == selected["request_id"])
        require(d["engine"]["engine_id"] == selected["engine_id"])
    except _INVALID:
        return {"status": "server_evidence_missing"}
    return fleet_timebase.collect(
        report, plan_bytes, plan_pin, capture_bytes, capture_pin
    )
