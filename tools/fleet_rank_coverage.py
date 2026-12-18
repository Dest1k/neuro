"""Offline-only assembly of the coverage fragment of neuro.fleet.server.v1."""

import json
from hashlib import sha256

if __package__:
    from . import fleet_id_join, fleet_timebase
    from .fleet_server_evidence import (
        _errors,
        _fields,
        _identifier,
        _uint,
        _unique,
        calls_sha256,
    )
else:
    import fleet_id_join
    import fleet_timebase
    from fleet_server_evidence import (
        _errors,
        _fields,
        _identifier,
        _uint,
        _unique,
        calls_sha256,
    )

_INVALID = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
    RecursionError,
)


ROLES = "gateway engine rank0 rank1 rank2 rank3"
BASE = "errors oom preemptions"


def require(ok):
    if not ok:
        raise ValueError("incomplete coverage")


def _roster(plan, clock):
    _fields(plan, "run first_ns last_ns owners")
    _identifier(plan["run"])
    require(_uint(plan["first_ns"]) < _uint(plan["last_ns"]))
    owners = plan["owners"]
    _fields(owners, ROLES)
    sources, processes, devices, groups, counters = set(), set(), set(), set(), set()
    for name, owner in owners.items():
        rank = name.startswith("rank")
        _fields(
            owner,
            "scope producer incarnation auditor generation channels"
            + (" group tp device" if rank else "")
            + (" domain" if clock is not None else ""),
        )
        if clock is not None:
            require(
                fleet_timebase.freeze(owner["domain"])
                == fleet_timebase.freeze(clock["domain"])
            )
            if rank:
                # The four TP4 workers are separate processes. The timing
                # observer can legitimately put e.g. gate and client together.
                require(
                    all(
                        owner["incarnation"] != source["process"]["incarnation"]
                        for source in clock["sources"].values()
                    )
                )
            else:
                require(
                    owner["incarnation"]
                    == clock["sources"][name]["process"]["incarnation"]
                )
        require(owner["scope"] == ("worker" if rank else name))
        if rank:
            require(_uint(owner["tp"]) == int(name[-1]))
            devices.add(_identifier(owner["device"]))
            groups.add(_identifier(owner["group"]))
        sources.update((_identifier(owner["producer"]), _identifier(owner["auditor"])))
        processes.add(_identifier(owner["incarnation"]))
        _identifier(owner["generation"])
        _fields(owner["channels"], BASE + (" cuda_oom" if rank else ""))
        for channel in owner["channels"].values():
            require(_identifier(channel) not in counters)
            counters.add(channel)
    require(
        len(sources) == 12
        and len(processes) == 6
        and len(devices) == 4
        and len(groups) == 1
    )


def _values(row, keys):
    _fields(row, " ".join(keys))
    return {k: _uint(row[k]) for k in keys}


def _read(raw, pin):
    require(type(raw) is bytes and 0 < len(raw) <= 262144)
    require(type(pin) is str and sha256(raw).hexdigest() == pin)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _row(plan, name, parts, pins):
    labels = "opening audit closing"
    _fields(parts, labels)
    _fields(pins, labels)
    before, spans, after = (_read(parts[key], pins[key]) for key in labels.split())
    require(type(spans) is list and spans)
    owner = plan["owners"][name]
    keys = owner["channels"].keys()
    start, stop = plan["first_ns"], plan["last_ns"]
    position, seq = start, _uint(before["seq"])
    increments = {k: 0 for k in keys}
    for i, record in enumerate((before, *spans, after)):
        part = 0 < i <= len(spans)
        _fields(
            record,
            "run owner issuer seq "
            + (
                "left_ns right_ns complete dropped resets restarts increments"
                if part
                else "at_ns totals"
            ),
        )
        require(record["run"] == plan["run"] and _uint(record["seq"]) == seq)
        seq += 1
        # Exact identity, including TP group, device, instance, generation and
        # individual channel provenance. Do not equate booleans with ordinals.
        observed = record["owner"]
        require(fleet_timebase.freeze(observed) == fleet_timebase.freeze(owner))
        if part:
            require(record["issuer"] == owner["auditor"] and record["complete"] is True)
            require(
                all(_uint(record[k]) == 0 for k in ("dropped", "resets", "restarts"))
            )
            require(
                _uint(record["left_ns"]) == position < _uint(record["right_ns"]) <= stop
            )
            position = record["right_ns"]
            for k, v in _values(record["increments"], keys).items():
                increments[k] += v
        else:
            require(
                record["issuer"] == owner["producer"]
                and _uint(record["at_ns"]) == position
            )
    require(position == stop)
    initial, final = _values(before["totals"], keys), _values(after["totals"], keys)
    # Independent lossless interval counts must account for both boundary reads.
    require(all(initial[k] + increments[k] == final[k] for k in keys))
    return dict(
        first_ns=start, last_ns=stop, complete=True, dropped=0, resets=0, **increments
    )


def _assemble(plan, captures, pins, *, clock=None):
    _roster(plan, clock)
    _fields(captures, ROLES)
    _fields(pins, ROLES)
    coverage = {
        name: _row(plan, name, captures[name], pins[name]) for name in ROLES.split()
    }
    totals = _errors(coverage, plan["first_ns"], plan["last_ns"])
    return {"status": "coverage_only", "coverage": coverage, "totals": totals}


def prepare(plan, captures, pins):
    """Standalone projection for counter checks. No binding to a client window."""
    try:
        return _assemble(plan, captures, pins)
    except _INVALID:
        return {"status": "server_evidence_missing"}


def prepare_linked(
    report,
    plan_bytes,
    plan_pin,
    capture_bytes,
    capture_pin,
    *,
    identity_plan,
    captures,
    pins,
    coverage_bytes,
    coverage_pin,
    records,
):
    """Bind all six sources to a completed window and a comparable TIMEBASE1 stream.

    Supply the same clock and identity inputs as fleet_id_join.collect_linked.
    The observer separately pins a manifest of the original coverage plan,
    completed calls digest and 18 part digests. Never accept pins from a client.
    Even a complete fragment provides neither token times nor qualification.
    """
    try:
        manifest = fleet_timebase.pinned(coverage_bytes, coverage_pin)
        _fields(manifest, "plan calls_sha256 pins")
        plan = manifest["plan"]
        calls = report["calls"]
        require(manifest["calls_sha256"] == calls_sha256(calls))
        require(_uint(calls[0]["batch"][0]["request_in_ns"]) == plan["first_ns"])
        require(_uint(calls[-1]["batch"][-1]["done_ns"]) == plan["last_ns"])
        clock = fleet_timebase.pinned(plan_bytes, plan_pin)
        require(plan["run"] == clock["group"]["run"])
        timing = fleet_id_join.collect_linked(
            report,
            plan_bytes,
            plan_pin,
            capture_bytes,
            capture_pin,
            identity_plan=identity_plan,
            captures=captures,
            pins=pins,
        )
        require(timing["status"] == "comparable")
        result = _assemble(plan, records, manifest["pins"], clock=clock)
        result["binding"] = {
            "run": plan["run"],
            "calls_sha256": manifest["calls_sha256"],
            "manifest_sha256": coverage_pin,
        }
        return result
    except _INVALID:
        return {"status": "server_evidence_missing"}
