#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import math
import platform
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

INTEGER_FIELDS = {
    "series_ordinal",
    "series_id",
    "attempt_index",
    "elapsed_ns",
    "write_calls",
    "write_bytes",
    "write_ns",
    "rename_calls",
    "rename_ns",
    "fsync_calls",
    "fsync_file_calls",
    "fsync_dir_calls",
    "fsync_ns",
    "fsync_file_ns",
    "fsync_dir_ns",
}


def execute(probe, *args, log):
    result = subprocess.run(
        [str(probe), *map(str, args)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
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


def metrics(rows):
    return {
        "elapsed_ns": stats([row["elapsed_ns"] for row in rows]),
        "durable_io_ns": stats(
            [row["write_ns"] + row["rename_ns"] + row["fsync_ns"] for row in rows]
        ),
        "write_calls": sum(row["write_calls"] for row in rows),
        "write_bytes": sum(row["write_bytes"] for row in rows),
        "rename_calls": sum(row["rename_calls"] for row in rows),
        "fsync_calls": sum(row["fsync_calls"] for row in rows),
        "fsync_file_calls": sum(row["fsync_file_calls"] for row in rows),
        "fsync_dir_calls": sum(row["fsync_dir_calls"] for row in rows),
        "write_ns_per_operation": statistics.fmean(row["write_ns"] for row in rows),
        "rename_ns_per_operation": statistics.fmean(row["rename_ns"] for row in rows),
        "fsync_file_ns": stats([row["fsync_file_ns"] for row in rows]),
        "fsync_dir_ns": stats([row["fsync_dir_ns"] for row in rows]),
        "fsync_ns_per_operation": statistics.fmean(row["fsync_ns"] for row in rows),
    }


def position(index):
    return "first" if index == 0 else "later"


def validate_run(rows, name, mode, pair):
    """Match every publication to the expected operation on this single-job ledger."""
    phases = ("claim", "reserve", "finish")
    for offset, row in enumerate(rows):
        for field in INTEGER_FIELDS:
            row[field] = int(row[field])
        ordinal, index = divmod(offset // len(phases), 64)
        phase = phases[offset % len(phases)]
        actual = (row["run"], row["mode"], row["series_ordinal"], row["series_id"],
                  row["attempt_index"], row["phase"])
        if actual != (name, mode, ordinal, ordinal + 1, index, phase):
            raise RuntimeError(f"unexpected identity or phase in {name} row {offset}")
        expected = int(index == 0 if phase == "claim" else mode == "ordinary")
        counts = (row["write_calls"], row["rename_calls"], row["fsync_calls"],
                  row["fsync_file_calls"], row["fsync_dir_calls"])
        if counts != (expected, expected, 2 * expected, expected, expected):
            raise RuntimeError(f"unexpected publication in {name} row {offset}")
        if row["fsync_ns"] != row["fsync_file_ns"] + row["fsync_dir_ns"]:
            raise RuntimeError(f"inconsistent fsync time in {name} row {offset}")
        io_ns = row["write_ns"] + row["rename_ns"] + row["fsync_ns"]
        if any(row[k] < 0 for k in INTEGER_FIELDS) or io_ns > row["elapsed_ns"]:
            raise RuntimeError(f"invalid counters in {name} row {offset}")
        if (row["write_bytes"] > 0) != bool(expected) or (not expected and io_ns):
            raise RuntimeError(f"unexpected I/O in {name} row {offset}")
        row["pair"] = pair
        row["position"] = position(index)


def main():
    parser = argparse.ArgumentParser(description="Measure stock MinerLedger claim/reserve/miss paths")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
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

    execute(probe, "verify", work / "verification", log=work / "verification.log")
    verification = json.loads((work / "verification" / "verification.json").read_text())
    if (verification.get("schema") != "neuro.claimcpu10.verification.v2"
            or verification.get("passed") is not True
            or verification["storage_error"]["injected_fsyncs"] != 2):
        raise RuntimeError("probe verification did not pass")

    rows = []
    run_order = []
    for pair in range(args.pairs):
        modes = ("ordinary", "grouped") if pair % 2 == 0 else ("grouped", "ordinary")
        run_order.append({"pair": pair, "modes": modes})
        for mode in modes:
            name = f"pair-{pair:02d}-{mode}"
            root = work / name
            execute(probe, "measure", mode, root, log=work / f"{name}.log")
            with (root / "samples.csv").open(newline="") as source:
                current = list(csv.DictReader(source))
            if len(current) != 8 * 64 * 3:
                raise RuntimeError(f"wrong sample count in {name}: {len(current)}")
            validate_run(current, name, mode, pair)
            rows.extend(current)

    phase_groups = defaultdict(list)
    attempt_groups = defaultdict(list)
    attempts = {}
    for row in rows:
        phase_groups[(row["mode"], row["phase"], row["position"])].append(row)
        key = (row["run"], row["mode"], row["pair"], row["series_ordinal"], row["attempt_index"])
        attempt = attempts.setdefault(
            key,
            {"elapsed_ns": 0, "durable_io_ns": 0, "rename_calls": 0, "phases": set()},
        )
        attempt["elapsed_ns"] += row["elapsed_ns"]
        attempt["durable_io_ns"] += row["write_ns"] + row["rename_ns"] + row["fsync_ns"]
        attempt["rename_calls"] += row["rename_calls"]
        attempt["phases"].add(row["phase"])
    for key, attempt in attempts.items():
        if attempt["phases"] != {"claim", "reserve", "finish"}:
            raise RuntimeError(f"incomplete attempt: {key}")
        _, mode, _, _, index = key
        attempt_groups[(mode, position(index))].append(attempt)

    phase_results = []
    for (mode, phase, place), group in sorted(phase_groups.items()):
        phase_results.append({"mode": mode, "phase": phase, "position": place, **metrics(group)})
    attempt_results = []
    for (mode, place), group in sorted(attempt_groups.items()):
        attempt_results.append(
            {
                "mode": mode,
                "position": place,
                "count": len(group),
                "elapsed_ns": stats([item["elapsed_ns"] for item in group]),
                "durable_io_ns": stats([item["durable_io_ns"] for item in group]),
                "publications": sum(item["rename_calls"] for item in group),
            }
        )
    lookup = {(item["mode"], item["position"]): item for item in attempt_results}
    comparisons = []
    for place in ("first", "later"):
        ordinary = lookup[("ordinary", place)]["elapsed_ns"]["mean"]
        grouped = lookup[("grouped", place)]["elapsed_ns"]["mean"]
        comparisons.append(
            {
                "position": place,
                "ordinary_mean_ns": ordinary,
                "grouped_mean_ns": grouped,
                "saved_mean_ns": ordinary - grouped,
                "ordinary_over_grouped": ordinary / grouped,
            }
        )

    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()
    summary = {
        "schema": "neuro.claimcpu10.measurement.v1",
        "source_revision_at_measurement": revision,
        "ledger_source_sha256": hashlib.sha256((root / "native/host/miner_ledger.cpp").read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "fixture_sha256": hashlib.sha256((probe.parent / "gapengine/fixture.hpp").read_bytes()).hexdigest(),
        "probe_sha256": hashlib.sha256(probe.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "series_per_run": 8,
        "attempts_per_series": 64,
        "pairs": args.pairs,
        "run_order": run_order,
        "phase_results": phase_results,
        "attempt_results": attempt_results,
        "comparisons": comparisons,
        "verification": verification,
        "notes": [
            "Only durations inside one process are compared; cross-process timestamps are not used.",
            "durable_io_ns is the sum of wrapped write, rename and fsync calls, not a complete rewrite decomposition.",
            "Constructor, next_connection, lose_connection and reopen checks are outside the measured loop.",
        ],
    }
    destination = work / "summary.json"
    destination.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"summary": str(destination), "comparisons": comparisons}, indent=2))


if __name__ == "__main__":
    main()
