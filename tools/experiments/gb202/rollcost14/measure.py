#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import math
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from fleet_drain import _record_bytes

DERIVED = {
    "transition_ns": ("compute64_end", "compute65"),
    "poll_ns": ("poll_begin", "poll_end"),
    "file_fsync_ns": ("file_entry", "file_return"),
    "dir_fsync_ns": ("dir_entry", "dir_return"),
}
HOLD_DERIVED = {
    "hold_to_received_ns": ("hold_start", "received3"),
    "dir_return_to_read_ns": ("dir_return", "read3"),
    "ack_delivery_ns": ("ack3", "received3"),
    "hold_to_grant_ns": ("hold_start", "grant4"),
    "grant_to_compute_ns": ("grant4", "compute65"),
    "hold_to_compute_ns": ("hold_start", "compute65"),
    "hold_to_dir_return_ns": ("hold_start", "dir_return"),
    "read_to_received_ns": ("read3", "received3"),
    "received_to_grant_ns": ("received3", "grant4"),
    "grant_to_read_ns": ("grant4", "read4"),
    "read_to_compute_ns": ("read4", "compute65"),
}
DERIVED.update(HOLD_DERIVED)
COUNTERS = (
    "cancelled", "resume_index", "next_index", "requested_calls", "forced_calls",
    "permit_result", "admit_calls", "poll_reads", "poll_read_data",
)


def execute(probe, scenario, variant, root, log):
    result = subprocess.run(
        [str(probe), scenario, variant, str(root)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=45,
        check=False,
    )
    log.write_text(result.stdout)
    if result.returncode:
        raise RuntimeError(f"probe failed ({result.returncode}): {log}: {result.stdout.strip()}")


def stats(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "min": ordered[0],
        "max": ordered[-1],
    }


def validate(root, scenario, variant):
    result = json.loads((root / "result.json").read_text())
    if result["schema"] != "neuro.rollcost14.result.v1" or result["scenario"] != scenario or result["variant"] != variant:
        raise ValueError(f"wrong schema or mode in {root}")
    if any(type(value) is not int for key, value in result.items()
           if key not in {"schema", "scenario", "variant"}):
        raise ValueError(f"non-integer result in {root}")
    if result["series"] != 2 or not (
            0 < result["compute64_end"] <= result["file_entry"] <= result["file_return"]
            <= result["dir_entry"] <= result["dir_return"] <= result["poll_begin"]
            <= result["poll_end"] <= result["compute65"]):
        raise ValueError(f"missing rollover poll in {root}")
    # The probe does not timestamp the initial GRANT. The initial trim and
    # NRESUME1 still bound the first completion and all subsequent work.
    commands = {2: (0, 0, 1000)}
    snapshots = {1: 0}
    if scenario == "hold":
        commands.update({3: (result["hold_start"], 0, 0), 4: (result["grant4"], 0, 1000)})
        snapshots[3] = 64 * 61440
    raw = (root / "events.log").read_bytes()
    events, actual = _record_bytes(raw, commands, generation="0123456789abcdef0123456789abcdef")
    if (len(raw.splitlines()) != len(commands) + 1 or actual != snapshots
            or events.keys() != commands.keys() or events[2][0] > result["compute64_end"]):
        raise ValueError(f"incomplete or inconsistent worker events in {root}")
    expected_forced = result["requested_calls"] if variant == "refresh" else 0
    if result["forced_calls"] != expected_forced:
        raise ValueError(f"refresh was not controlled in {root}")
    if scenario == "continuous":
        if (result["calls"], result["attempts"], result["cancelled"], result["next_index"],
                result["requested_calls"], result["permit_result"], result["admit_calls"]) != (66, 66, 0, 2, 1, 1, 66):
            raise ValueError(f"wrong continuous counts in {root}: {result}")
        if (result["calls_at_ack"] != -1 or result["drops"] != 1 or result["resume_index"]
                or any(result[k] for k in ("hold_start", "read3", "drop3", "ack3", "received3", "grant4", "read4"))
                or result["poll_read_data"] or not expected_forced <= result["poll_reads"] <= 1):
            raise ValueError(f"unexpected continuous observations in {root}")
    else:
        lost = result["permit_result"]
        if lost not in (0, 1) or result["cancelled"] != lost or result["resume_index"] != lost:
            raise ValueError(f"wrong HOLD reservation in {root}")
        if (result["calls"], result["calls_at_ack"], result["attempts"], result["next_index"],
                result["drops"], result["admit_calls"]) != (65, 64, 65, 1 + lost, 2, 65 + lost):
            raise ValueError(f"wrong HOLD counts in {root}: {result}")
        if variant == "refresh" and lost:
            raise ValueError(f"refresh cancelled index zero in {root}")
        seen, admitted, submit, done, ack = events[3]
        if not (result["file_entry"] <= result["hold_start"] <= result["file_return"]
                and events[2][0] <= admitted <= submit <= result["compute64_end"] <= done <= result["file_entry"]
                and result["poll_begin"] <= result["read3"] <= seen <= result["drop3"] <= ack
                <= result["ack3"] <= result["received3"] <= result["grant4"] <= result["read4"]
                <= events[4][1] <= result["compute65"] <= events[4][0]):
            raise ValueError(f"early ACK or inconsistent resume in {root}")
        # A cached positive answer can lose index zero at final admission.
        # Otherwise the first poll handles HOLD, then the rollover is retried.
        reads = (result["poll_reads"], result["poll_read_data"])
        if lost:
            valid_poll = reads == (0, 0) and result["poll_end"] <= result["read3"]
        else:
            expected = {(2, 1)} if variant == "refresh" else {(1, 1), (2, 1)}
            valid_poll = reads in expected and result["ack3"] <= result["poll_end"]
        if result["requested_calls"] != 2 - lost or not valid_poll:
            raise ValueError(f"inconsistent rollover calls in {root}")
    # Original column name. poll_end is a wrapper timestamp AFTER permitted returns.
    result["grant_before_poll_return"] = int(bool(result["grant4"]) and result["grant4"] <= result["poll_end"])
    for name, (begin, end) in DERIVED.items():
        result[name] = 0 if scenario == "continuous" and name in HOLD_DERIVED else result[end] - result[begin]
    return result


def main():
    parser = argparse.ArgumentParser(description="Paired cost of permitted(bool) rollover refresh")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=12)
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    probe = args.probe.resolve()
    if not probe.is_file():
        parser.error(f"missing probe: {probe}")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error(f"--work must be a new or empty directory: {work}")
    work.mkdir(parents=True, exist_ok=True)
    csv_path = args.csv.resolve()
    if csv_path.exists():
        parser.error(f"refusing to overwrite CSV: {csv_path}")
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    groups = defaultdict(list)
    rows = []
    run_order = []
    for scenario in ("continuous", "hold"):
        for pair in range(args.pairs):
            variants = ("refresh", "cached") if pair % 2 == 0 else ("cached", "refresh")
            run_order.append({"scenario": scenario, "pair": pair, "variants": variants})
            for variant in variants:
                name = f"{scenario}-{pair:02d}-{variant}"
                root = work / name
                execute(probe, scenario, variant, root, work / f"{name}.log")
                row = validate(root, scenario, variant)
                row["sample"] = pair
                groups[(scenario, variant)].append(row)
                rows.append(row)

    results = []
    for (scenario, variant), group in sorted(groups.items()):
        results.append({
            "scenario": scenario,
            "variant": variant,
            "count": len(group),
            "timings": {name: stats([row[name] for row in group]) for name in DERIVED},
            "cancelled": sum(row["cancelled"] for row in group),
            "grant_before_poll_return": sum(row["grant_before_poll_return"] for row in group),
            "next_indices": sorted({row["next_index"] for row in group}),
        })
    comparisons = {}
    for scenario in ("continuous", "hold"):
        fields = ("transition_ns", "poll_ns") if scenario == "continuous" else (*HOLD_DERIVED, "transition_ns")
        comparisons[scenario] = {}
        for field in fields:
            differences = [refresh[field] - cached[field] for refresh, cached in zip(
                groups[(scenario, "refresh")], groups[(scenario, "cached")], strict=True)]
            comparisons[scenario][field] = stats(differences)

    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()
    summary = {
        "schema": "neuro.rollcost14.measurement.v1",
        "source_revision_at_measurement": revision,
        "miner_engine_source_sha256": hashlib.sha256((root / "native/host/miner_engine.cpp").read_bytes()).hexdigest(),
        "inference_gate_source_sha256": hashlib.sha256((root / "native/host/inference_gate.cpp").read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "probe_sha256": hashlib.sha256(probe.read_bytes()).hexdigest(),
        "pairs_per_scenario": args.pairs,
        "run_order": run_order,
        "results": results,
        "paired_refresh_minus_cached_ns": comparisons,
        "notes": [
            "The cached wrapper changes only the force_refresh argument passed to the real permitted(bool).",
            "HOLD GRANT is sent immediately after the complete ACK line, without waiting for permitted to return.",
            "All ordinary result fields are read after join; only atomics and pipe frames synchronize the live controller.",
            "HOLD file_fsync_ns includes the control barrier. grant4 is the start of the GRANT write.",
            "grant_before_poll_return compares against poll_end in the wrapper after permitted returns.",
            "Continuous HOLD-only columns are zero placeholders. No GPU or live inference effect is implied.",
        ],
    }
    (work / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    columns = ["scenario", "sample", "variant", "grant_before_poll_return", *COUNTERS, *DERIVED]
    with csv_path.open("x", newline="") as out:
        writer = csv.DictWriter(out, columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row[key] for key in columns})
    print(json.dumps({"summary": str(work / "summary.json"), "csv": str(csv_path),
                      "comparisons": comparisons}, indent=2))


if __name__ == "__main__":
    main()
