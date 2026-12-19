#!/usr/bin/env python3
import argparse
import hashlib
import json
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

MODES = ("plain", "counted", "steady", "wall", "read")


def execute(probe, mode, root, log):
    result = subprocess.run([str(probe), mode, str(root)], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=30, check=False)
    log.write_text(result.stdout)
    if result.returncode:
        raise RuntimeError(f"probe failed ({result.returncode}): {log}: {result.stdout.strip()}")


def main():
    parser = argparse.ArgumentParser(description="Separate clock and EAGAIN costs from admission")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=8)
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    probe = args.probe.resolve()
    if not probe.is_file():
        parser.error(f"missing probe: {probe}")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error("--work must be new or empty")
    work.mkdir(parents=True, exist_ok=True)

    rows = defaultdict(list)
    for pair in range(args.pairs):
        for leg, order in enumerate((MODES, MODES[::-1])):
            for mode in order:
                name = f"{pair:02d}-{leg}-{mode}"
                root = work / name
                execute(probe, mode, root, work / f"{name}.log")
                result = json.loads((root / "result.json").read_text())
                if result["schema"] != "neuro.pipeclock22.result.v1" or result["mode"] != mode:
                    raise ValueError(f"wrong result in {root}")
                if result["iterations"] != 20000 or result["elapsed_ns"] <= 0:
                    raise ValueError(f"wrong iteration count in {root}")
                if mode == "counted" and (result["reads"] != 20000 or result["empty_reads"] != 20000 or
                                          result["steady_calls"] != 60000 or result["wall_calls"] != 20000):
                    raise ValueError(f"observer did not count real calls in {root}")
                if mode == "plain" and (result["reads"] or result["empty_reads"] or
                                        result["steady_calls"] or result["wall_calls"]):
                    raise ValueError(f"plain observer was enabled in {root}")
                if mode in ("plain", "counted") and not 15 < result["last_frame_bytes"] <= 99:
                    raise ValueError(f"wrong frame size in {root}")
                rows[mode].append(result)

    per_mode = {}
    for mode, values in rows.items():
        per_mode[mode] = {"elapsed_ns_mean": statistics.fmean(v["elapsed_ns"] for v in values),
                          "elapsed_ns_median": statistics.median(v["elapsed_ns"] for v in values)}
        if mode == "counted":
            for field in ("steady_calls", "wall_calls", "reads", "empty_reads"):
                per_mode[mode][field + "_mean"] = statistics.fmean(v[field] for v in values)
    counted_overhead = statistics.fmean(
        counted["elapsed_ns"] - plain["elapsed_ns"] for counted, plain in zip(rows["counted"], rows["plain"]))
    steady_cost = per_mode["steady"]["elapsed_ns_mean"] / 20000
    wall_cost = per_mode["wall"]["elapsed_ns_mean"] / 20000
    read_cost = per_mode["read"]["elapsed_ns_mean"] / 20000
    steady_count = per_mode["counted"]["steady_calls_mean"] / 20000
    wall_count = per_mode["counted"]["wall_calls_mean"] / 20000
    clock_estimate = steady_count * steady_cost + wall_count * wall_cost + read_cost
    baseline = per_mode["plain"]["elapsed_ns_mean"] / 20000
    summary = {
        "schema": "neuro.pipeclock22.measurement.v1",
        "iterations_per_run": 20000,
        "pairs_per_mode": args.pairs,
        "per_mode": per_mode,
        "counted_overhead_ns_per_admit": counted_overhead / 20000,
        "steady_now_ns_per_call": steady_cost,
        "wall_now_ns_per_call": wall_cost,
        "empty_read_ns_per_call": read_cost,
        "steady_calls_per_admit": steady_count,
        "wall_calls_per_admit": wall_count,
        "clock_plus_read_estimate_ns_per_admit": clock_estimate,
        "plain_admit_ns": baseline,
        "estimate_share_of_plain_admit": clock_estimate / baseline,
        "estimate_share_of_pipecpu9_quiet_minus_lease": clock_estimate / 33665,
        "probe_sha256": hashlib.sha256(probe.read_bytes()).hexdigest(),
        "clock_source_sha256": hashlib.sha256(Path(__file__).with_name("clock.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "notes": [
            "No per-attempt nested timing is used inside admit_prepared; only counters and outer series times are measured.",
            "The estimate uses the observed steady and wall counts plus one EAGAIN per call. Costs are measured separately.",
            "Local call costs are not server measurements and do not decompose the whole control path.",
        ],
    }
    (work / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
