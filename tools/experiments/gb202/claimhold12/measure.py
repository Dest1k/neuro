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
    "entry_to_hold_ns": ("file_entry", "hold_start"),
    "hold_write_ns": ("hold_start", "hold_end"),
    "file_fsync_ns": ("file_call", "file_return"),
    "hold_to_dir_return_ns": ("hold_start", "dir_return"),
    "dir_return_to_read_ns": ("dir_return", "read3"),
    "dir_fsync_ns": ("dir_entry", "dir_return"),
    "hold_to_read_ns": ("hold_start", "read3"),
    "hold_to_reclaim_ns": ("hold_start", "drop3"),
    "hold_to_internal_ack_ns": ("hold_start", "internal_ack"),
    "hold_to_capture_ns": ("hold_start", "ack3"),
    "ack_write_ns": ("ack_write_begin", "ack_write_end"),
    "ack_delivery_ns": ("ack3", "received3"),
    "hold_to_received_ns": ("hold_start", "received3"),
    "ack_after_dir_ns": ("dir_return", "ack3"),
    "hold_to_grant_ns": ("hold_start", "grant4"),
    "grant_to_compute_ns": ("grant4", "compute65"),
}


def execute(probe, mode, root, log):
    result = subprocess.run(
        [str(probe), mode, str(root)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=40,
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


def validate(root, mode):
    result = json.loads((root / "result.json").read_text())
    if (result["schema"] != "neuro.claimhold12.result.v2"
            or mode not in ("observed", "barrier", "postclaim") or result["mode"] != mode
            or any(type(v) is not int for k, v in result.items() if k not in ("schema", "mode"))):
        raise ValueError(f"wrong schema or mode in {root}")
    counts = ("calls", "calls_at_ack", "attempts", "drops", "series")
    if tuple(result[k] for k in counts) != (65, 64, 65, 2, 2):
        raise ValueError(f"wrong engine counts in {root}")
    lost = result["permit_result"]
    if (lost not in (0, 1) or result["cancelled"] != lost or result["resume_index"] != lost
            or result["next_index"] != 1 + lost
            or result["prototype_result"] != (0 if mode == "postclaim" else -1)
            or (mode == "postclaim" and lost)):
        raise ValueError(f"wrong reservation or resume in {root}")

    def ordered(*keys):
        times = [result[key] for key in keys]
        if times[0] <= 0 or times != sorted(times):
            raise ValueError(f"wrong ordering {keys} in {root}")

    ordered("file_entry", "file_call", "file_return", "dir_entry", "dir_return", "read3")
    ordered("file_entry", "hold_start", "dir_return", "permit3", "grant4")
    ordered("hold_start", "hold_end", "grant4")
    if mode != "observed":
        ordered("hold_end", "file_call")
    # Receiving a complete frame can precede the writer's return timestamp.
    ordered("ack3", "ack_write_begin", "ack_write_end", "read4")
    ordered("ack_write_begin", "received3", "grant4", "read4", "compute65")
    if lost:
        ordered("hold_end", "permit3", "read3")
    else:
        ordered("ack_write_end", "permit3")

    raw = (root / "events.log").read_bytes()
    commands = {2: (0, 0, 1000), 3: (result["hold_start"], 0, 0), 4: (result["grant4"], 0, 1000)}
    events, snapshots = _record_bytes(raw, commands, generation="0123456789abcdef0123456789abcdef")
    if (len(raw.splitlines()) != 4 or set(events) != {2, 3, 4}
            or snapshots != {1: 0, 3: 64 * 61440}):
        raise ValueError(f"wrong frame sequence or completed work in {root}")
    seen, admit, _, done, ack = events[3]
    if not (events[2][0] <= admit <= done <= result["file_entry"]
            and result["read3"] <= seen <= result["drop3"] <= ack <= result["ack3"]
            and result["read4"] <= events[4][1] <= result["compute65"] <= events[4][0]):
        raise ValueError(f"wire timestamps disagree with engine in {root}")
    result["internal_ack"] = ack
    result["hold_in_file_call"] = int(result["file_call"] <= result["hold_start"] <= result["file_return"])
    result["hold_in_dir_call"] = int(result["dir_entry"] <= result["hold_start"] <= result["dir_return"])
    for name, (begin, end) in DERIVED.items():
        result[name] = result[end] - result[begin]
    return result


def summarize(rows):
    return {name: stats([row[name] for row in rows]) for name in DERIVED}


def main():
    parser = argparse.ArgumentParser(description="Measure HOLD handling during rollover ledger publication")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--observed", type=int, default=8)
    parser.add_argument("--pairs", type=int, default=8)
    args = parser.parse_args()
    if args.observed < 1 or args.pairs < 1:
        parser.error("observed and pairs must be positive")
    probe = args.probe.resolve()
    if not probe.is_file():
        parser.error(f"missing probe: {probe}")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error(f"--work must be a new or empty directory: {work}")
    work.mkdir(parents=True, exist_ok=True)

    rows = []
    observed_order = []
    for index in range(args.observed):
        name = f"observed-{index:02d}"
        root = work / name
        execute(probe, "observed", root, work / f"{name}.log")
        rows.append(validate(root, "observed"))
        observed_order.append(index)
    run_order = []
    for pair in range(args.pairs):
        modes = ("barrier", "postclaim") if pair % 2 == 0 else ("postclaim", "barrier")
        run_order.append({"pair": pair, "modes": modes})
        for mode in modes:
            name = f"pair-{pair:02d}-{mode}"
            root = work / name
            execute(probe, mode, root, work / f"{name}.log")
            rows.append(validate(root, mode))

    groups = defaultdict(list)
    for row in rows:
        groups[row["mode"]].append(row)
    results = []
    for mode, group in sorted(groups.items()):
        results.append({
            "mode": mode,
            "count": len(group),
            "timings": summarize(group),
            "hold_in_file_call": sum(row["hold_in_file_call"] for row in group),
            "hold_in_dir_call": sum(row["hold_in_dir_call"] for row in group),
            "cached_permit": sum(row["permit_result"] == 1 for row in group),
            "cancelled": sum(row["cancelled"] for row in group),
            "next_indices": sorted({row["next_index"] for row in group}),
        })
    columns = ["mode", "hold_in_file_call", "hold_in_dir_call", "cancelled",
               "resume_index", "next_index", *DERIVED]
    with (work / "samples.csv").open("x", newline="") as out:
        writer = csv.DictWriter(out, ["sample", *columns], lineterminator="\n")
        writer.writeheader()
        for i, row in enumerate(rows):
            j = i if i < args.observed else (i - args.observed) // 2
            writer.writerow(dict(sample=j, **{key: row[key] for key in columns}))
    comparison = {}
    for key in ("hold_to_internal_ack_ns", "hold_to_received_ns", "dir_return_to_read_ns"):
        comparison[key] = stats([
            post[key] - base[key] for base, post in zip(groups["barrier"], groups["postclaim"], strict=True)
        ])

    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()
    summary = {
        "schema": "neuro.claimhold12.measurement.v2",
        "source_revision_at_measurement": revision,
        "miner_engine_source_sha256": hashlib.sha256((root / "native/host/miner_engine.cpp").read_bytes()).hexdigest(),
        "inference_gate_source_sha256": hashlib.sha256((root / "native/host/inference_gate.cpp").read_bytes()).hexdigest(),
        "miner_ledger_source_sha256": hashlib.sha256((root / "native/host/miner_ledger.cpp").read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "probe_sha256": hashlib.sha256(probe.read_bytes()).hexdigest(),
        "observed_runs": args.observed,
        "controlled_pairs": args.pairs,
        "run_order": run_order,
        "results": results,
        "postclaim_minus_barrier": comparison,
        "notes": [
            "Only durations within each process are used; absolute timestamps from different processes are never compared.",
            "Observed and deliberately delayed barrier runs are separate populations.",
            "Both controlled modes queue HOLD before the file fsync. No early ACK is allowed.",
            "Postclaim tests a forced gate read on the guaranteed HOLD path only.",
            "The controller waits for claim completion before GRANT in every mode, so grant-to-compute is not an optimization metric.",
        ],
    }
    destination = work / "summary.json"
    destination.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"summary": str(destination), "postclaim_minus_barrier": comparison}, indent=2))


if __name__ == "__main__":
    main()
