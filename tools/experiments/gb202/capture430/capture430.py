# SPDX-License-Identifier: MIT
"""Compose serial417 client and observer evidence with a public whitelist."""
import argparse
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
    args = parser.parse_args()
    if args.serial_source:
        sys.path.insert(0, str(args.serial_source))
        live19 = args.live19_source or args.serial_source.parent / "live19"
        if live19.is_dir():
            sys.path.insert(0, str(live19))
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
    if args.observer_only:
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
