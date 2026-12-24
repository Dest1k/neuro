# SPDX-License-Identifier: MIT
"""Compose serial417 client and observer evidence with a public whitelist."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys


_OUTCOMES = {"exact", "bounded", "incomplete", "no_data"}
_PHASES = {
    "prefill", "decode", "mixed", "dummy", "unknown", "stop", "unsupported",
    "transport", "integrity", "backlog", "stale", "no_data", "setup_error",
    "empty:no_stats", "empty:no_details", "details:no_timestamp",
}
_UNKNOWN = {"outcome", "history", "iteration_gaps", "expiry", "truncated"}
_REASONS = {"domain", "bracket", "order", "offset", "discontinuity",
            "outside-capture", "empty-inner"}
_FIELDS = ("runs", "packets_lo", "packets_hi", "envelope_ns", "envelopes")


def _uint(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name)
    return value


def _window(value):
    if not isinstance(value, dict):
        raise ValueError("window")
    return {"start_ns": _uint(value.get("start_ns"), "start_ns"),
            "end_ns": _uint(value.get("end_ns"), "end_ns")}


def _analysis(raw):
    if not isinstance(raw, dict) or raw.get("outcome") not in _OUTCOMES:
        raise ValueError("analysis outcome")
    unknown = raw.get("unknown")
    if (not isinstance(unknown, list)
            or any(type(reason) is not str or reason not in _UNKNOWN for reason in unknown)):
        raise ValueError("analysis unknown")
    phases = {}
    for phase, row in raw["phases"].items():
        if phase not in _PHASES or not isinstance(row, dict):
            raise ValueError("analysis phase")
        output = {field: _uint(row[field], field) for field in _FIELDS[:-1]}
        envelopes = row["envelopes"]
        if not isinstance(envelopes, list):
            raise ValueError("envelopes")
        output["envelopes"] = []
        for envelope in envelopes:
            if not isinstance(envelope, list) or len(envelope) != 2:
                raise ValueError("envelope")
            output["envelopes"].append([_uint(envelope[0], "envelope start"),
                                        _uint(envelope[1], "envelope end")])
        phases[phase] = output
    return {
        "outcome": raw["outcome"],
        "complete": raw["complete"] if type(raw["complete"]) is bool else None,
        "unknown": unknown,
        "phases": phases,
    }


def _phase_result(raw):
    if not isinstance(raw, dict):
        raise ValueError("phase result")
    status = raw.get("status")
    if status not in ("bounded", "empty", "unknown"):
        raise ValueError("phase status")
    attribution = raw["attribution"]
    if attribution not in ("bounded-time-only", "unknown", "none"):
        raise ValueError("phase attribution")
    result = {"status": status, "attribution": attribution}
    if status != "bounded":
        reason = raw.get("reason")
        if reason is not None:
            if reason not in _REASONS:
                raise ValueError("phase reason")
            result["reason"] = reason
        return result
    return {
        **result,
        "outer": _window(raw["outer"]),
        "inner": _window(raw["inner"]),
        "outer_analysis": _analysis(raw["outer_analysis"]),
        "inner_analysis": _analysis(raw["inner_analysis"]),
    }


def summarize_capture(records, *, seal, activations, plans, verified, same_recipe,
                      lines=(), align=None, domain=None):
    import serial417
    result = serial417.captures(
        records, seal=seal, activations=activations, plans=plans,
        verified=verified, same_recipe=same_recipe,
    )
    if align is None or type(domain) is not str or not domain.strip():
        phase = {"status": "unknown", "attribution": "unknown"}
    else:
        phase = serial417.phase_bounds(
            records["OBS"], lines, align=align, domain=domain, verified=verified)
    result["observer_phases"] = _phase_result(phase)
    return result


def summarize_observer(record, lines, *, generation, align, domain, verified):
    if type(generation) is not int or generation <= 0:
        raise ValueError("invalid generation")
    records = list(lines)
    if not records:
        raise ValueError("missing bound")
    first = json.loads(records[0])
    if first.get("event") != "bound" or first.get("generation") != generation:
        raise ValueError("generation mismatch")
    if type(first.get("generation")) is not int or first["generation"] <= 0:
        raise ValueError("invalid bound generation")
    if type(first.get("origin_monotonic_ns")) is not int or first["origin_monotonic_ns"] <= 0:
        raise ValueError("invalid capture origin")
    if align is None or type(domain) is not str or not domain.strip():
        phase = {"status": "unknown", "attribution": "unknown"}
    else:
        import serial417
        phase = serial417.phase_bounds(record, records, align=align,
                                       domain=domain, verified=verified)
    if phase["status"] != "bounded":
        complete = False
    else:
        complete = all(
            phase[name]["complete"] and phase[name]["outcome"] != "no_data"
            for name in ("outer_analysis", "inner_analysis")
        )
    return {
        "scope": "observer_evidence_only",
        "observer_phases": _phase_result(phase),
        "retained_complete": complete,
        "tail_unknown": not complete,
    }


def summarize_snapshot(raw, snapshot, *, record, generation, align, domain, verified):
    if type(raw) is not bytes or not raw.endswith(b"\n"):
        raise ValueError("snapshot must contain whole lines")
    if type(snapshot.get("bytes")) is not int or snapshot["bytes"] != len(raw):
        raise ValueError("snapshot length")
    if snapshot.get("sha256") != hashlib.sha256(raw).hexdigest():
        raise ValueError("snapshot digest")
    if snapshot.get("source") != "boot400.ndjson":
        raise ValueError("snapshot source")
    if snapshot.get("cid") != record["cid"] or snapshot.get("inv") != record["inv"]:
        raise ValueError("activation mismatch")
    if snapshot.get("seal") != record["seal"]:
        raise ValueError("operation mismatch")
    if snapshot.get("rid") != record["plan"]["rid"]:
        raise ValueError("request binding")
    first = json.loads(raw.split(b"\n", 1)[0].decode("ascii"))
    if set(first) != {"event", "state", "generation", "origin_monotonic_ns"}:
        raise ValueError("bound schema")
    if first.get("event") != "bound" or first.get("state") != "HOLD":
        raise ValueError("bound state")
    if (type(first.get("generation")) is not int or first["generation"] <= 0
            or type(first.get("origin_monotonic_ns")) is not int
            or first["origin_monotonic_ns"] <= 0):
        raise ValueError("bound identity")
    metadata_header = snapshot.get("header")
    if not isinstance(metadata_header, dict) or set(metadata_header) != set(first):
        raise ValueError("snapshot header schema")
    if (type(metadata_header.get("generation")) is not int
            or metadata_header["generation"] <= 0
            or type(metadata_header.get("origin_monotonic_ns")) is not int
            or metadata_header["origin_monotonic_ns"] <= 0):
        raise ValueError("snapshot header identity")
    if metadata_header != first:
        raise ValueError("snapshot header")
    if type(snapshot.get("trailing_bytes")) is not int or snapshot["trailing_bytes"] < 0:
        raise ValueError("trailing bytes")
    result = summarize_observer(record, raw.splitlines(), generation=generation,
                                align=align, domain=domain, verified=verified)
    result["retained_complete"] = (
        result["retained_complete"] and snapshot["trailing_bytes"] == 0)
    result["tail_unknown"] = (
        snapshot["trailing_bytes"] > 0 or not result["retained_complete"])
    return result


def summarize_pairview(records, raw, snapshot, *, seal, activations, plans,
                       generation, align, domain, verified, same_recipe,
                       tolerance_ns=None):
    import serial417
    result = serial417.captures(
        records, seal=seal, activations=activations, plans=plans,
        verified=verified, same_recipe=same_recipe,
    )
    if raw is None or not isinstance(snapshot, dict):
        phase = {"status": "unknown", "attribution": "unknown"}
        complete = False
    else:
        try:
            observed = summarize_snapshot(
                raw, snapshot, record=records["OBS"], generation=generation,
                align=align, domain=domain, verified=verified)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError, UnicodeError):
            phase = {"status": "unknown", "attribution": "unknown"}
            complete = False
        else:
            phase = observed["observer_phases"]
            complete = observed["retained_complete"]
    result["observer_phases"] = phase
    result["retained_complete"] = complete
    result["tail_unknown"] = not complete
    if tolerance_ns is not None:
        _uint(tolerance_ns, "tolerance_ns")
        import grouplag452
        result["group_lag"] = grouplag452.compare(
            records, seal=seal, activations=activations, plans=plans,
            verified=verified, same_recipe=same_recipe,
            tolerance_ns=tolerance_ns,
        )
    return result


def _encode_ndjson(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode("ascii")
    if not isinstance(value, (list, tuple)):
        raise TypeError("ndjson must be a string or list of strings")
    lines = []
    for line in value:
        if not isinstance(line, str):
            raise TypeError("ndjson line must be a string")
        lines.append(line.encode("ascii") + b"\n")
    return b"".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--serial-source", type=Path,
                        default=os.environ.get("NEURO_SERIAL417_SOURCE"))
    parser.add_argument("--live19-source", type=Path,
                        default=os.environ.get("NEURO_LIVE19_SOURCE"))
    parser.add_argument("--service-source", type=Path,
                        default=os.environ.get("NEURO_SERVICE414_SOURCE"))
    parser.add_argument("--align-source", type=Path,
                        default=os.environ.get("NEURO_ALIGN_SOURCE"))
    parser.add_argument("--observer-only", action="store_true")
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--pair-view", action="store_true")
    parser.add_argument("--lag-ns", type=int, default=None)
    parser.add_argument("--usage-source", type=Path,
                        default=os.environ.get("NEURO_USAGE237_SOURCE"))
    args = parser.parse_args()
    if args.serial_source:
        sys.path.insert(0, str(args.serial_source))
        live19 = args.live19_source or args.serial_source.parent / "live19"
        if live19.is_dir():
            sys.path.insert(0, str(live19))
        usage = args.usage_source or args.serial_source.parent / "usage237"
        if usage.is_dir():
                sys.path.insert(0, str(usage))
    if args.usage_source:
        sys.path.insert(0, str(args.usage_source))
    if args.service_source:
        sys.path.insert(0, str(args.service_source))
    align_source = args.align_source or Path(__file__).resolve().parents[1]
    for name in ("align416", "slicetime403"):
        path = align_source / name
        if path.is_dir():
            sys.path.insert(0, str(path))
    try:
        from align416 import analyze_client_window
    except ImportError:
        analyze_client_window = None
    payload = json.loads(args.input.read_text())
    if payload.get("domain") and analyze_client_window is None:
        raise ValueError("domain supplied without ALIGN416")
    if args.snapshot or args.pair_view:
        ndjson = payload.get("ndjson", [])
        if args.pair_view:
            try:
                raw = _encode_ndjson(ndjson)
            except (TypeError, UnicodeError):
                raw = None
        else:
            raw = _encode_ndjson(ndjson)
        if args.pair_view:
            generation = payload.get("generation")
            if payload.get("snapshot") is not None and generation is None:
                raise ValueError("generation required with snapshot")
            result = summarize_pairview(
                payload["records"], raw, payload.get("snapshot"),
                seal=payload["seal"], activations=payload["activations"],
                plans=payload["plans"], generation=generation,
                align=analyze_client_window, domain=payload.get("domain"),
                verified=payload["verified"], same_recipe=payload["same_recipe"],
                tolerance_ns=args.lag_ns)
        else:
            result = summarize_snapshot(
                raw, payload["snapshot"], record=payload["records"]["OBS"],
                generation=payload["generation"], align=analyze_client_window,
                domain=payload.get("domain"), verified=payload["verified"])
    elif args.observer_only:
        result = summarize_observer(
            payload["records"]["OBS"], payload.get("ndjson", []),
            generation=payload["generation"], align=analyze_client_window,
            domain=payload.get("domain"), verified=payload["verified"])
    else:
        result = summarize_capture(
            payload["records"], seal=payload["seal"],
            activations=payload["activations"], plans=payload["plans"],
            verified=payload["verified"], same_recipe=payload["same_recipe"],
            lines=payload.get("ndjson", []), align=analyze_client_window,
            domain=payload.get("domain"),
        )
    print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
