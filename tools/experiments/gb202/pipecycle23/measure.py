#!/usr/bin/env python3
import argparse
import hashlib
import json
import math
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path


def execute(probe, root, log):
    result = subprocess.run([str(probe), str(root)], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=70, check=False)
    log.write_text(result.stdout)
    if result.returncode:
        raise RuntimeError(f"probe failed ({result.returncode}): {log}: {result.stdout.strip()}")


def verify_build(probe, variant):
    build = probe.parent
    generated = build / "forcestamp/native/host/inference_gate.cpp"
    actual = hashlib.sha256(generated.read_bytes()).hexdigest()
    expected = "1434dbb1be4a83360b9ace60a864804080e7599aae4b034f398dbb685eca6c26"
    if actual != expected:
        raise ValueError(f"patched source hash mismatch for variant {variant}: {actual}")
    for target in ("cycle_inference_gate", "pipecycle23_probe"):
        flags = (build / f"CMakeFiles/{target}.dir/flags.make").read_text()
        definitions = [token for token in flags.split()
                       if token.split("=", 1)[0] == "-DNEURO_FORCESTAMP73"]
        if definitions != [f"-DNEURO_FORCESTAMP73={variant}"]:
            raise ValueError(f"{target} flag mismatch for variant {variant}")
    return actual


def stats(values):
    ordered = sorted(values)
    return {"count": len(ordered), "mean": statistics.fmean(ordered),
            "median": statistics.median(ordered),
            "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
            "min": ordered[0], "max": ordered[-1]}


def main():
    parser = argparse.ArgumentParser(description="Compare FORCESTAMP73=0/1 on the full controlled cycle")
    parser.add_argument("--probe-off", type=Path, required=True)
    parser.add_argument("--probe-on", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=8)
    args = parser.parse_args()
    if args.pairs < 1: parser.error("--pairs must be positive")
    probes = {0: args.probe_off.resolve(), 1: args.probe_on.resolve()}
    for probe in probes.values():
        if not probe.is_file(): parser.error(f"missing probe: {probe}")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error("--work must be new or empty")
    work.mkdir(parents=True, exist_ok=True)
    generated_hashes = {variant: verify_build(probe, variant) for variant, probe in probes.items()}

    groups = defaultdict(list)
    for pair in range(args.pairs):
        variants = (0, 1) if pair % 2 == 0 else (1, 0)
        for variant in variants:
            name = f"pair-{pair:02d}-{variant}"
            root = work / name
            execute(probes[variant], root, work / f"{name}.log")
            result = json.loads((root / "result.json").read_text())
            if (result["schema"] != "neuro.pipecycle23.result.v1" or result["variant"] != variant or
                result["attempts"] != 1128 or result["cancelled"] != 0 or result["next_index"] != 40 or
                result["elapsed_ns"] <= 0 or not result["hold_ack"] or not result["resume"] or
                not result["close_revoked"]):
                raise ValueError(f"invalid full-cycle result in {root}: {result}")
            groups[variant].append(result)

    results = {variant: stats([row["elapsed_ns"] for row in rows]) for variant, rows in groups.items()}
    differences = [off["elapsed_ns"] - on["elapsed_ns"] for off, on in zip(groups[0], groups[1], strict=True)]
    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                              stdout=subprocess.PIPE, text=True).stdout.strip()
    off_mean = results[0]["mean"]
    on_mean = results[1]["mean"]
    summary = {
        "schema": "neuro.pipecycle23.measurement.v1",
        "source_revision_at_measurement": revision,
        "measured_attempts_per_run": 1000,
        "warmup_attempts_excluded": 127,
        "compute_entry_bounds_1based": [128, 1128],
        "pairs": args.pairs,
        "results_by_variant": results,
        "off_minus_on_ns": stats(differences),
        "on_faster_pairs": sum(value > 0 for value in differences),
        "mean_saving_fraction": (off_mean - on_mean) / off_mean,
        "off_ns_per_attempt": off_mean / 1000,
        "on_ns_per_attempt": on_mean / 1000,
        "probe_off_sha256": hashlib.sha256(probes[0].read_bytes()).hexdigest(),
        "probe_on_sha256": hashlib.sha256(probes[1].read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "generated_source_sha256_by_variant": generated_hashes,
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "notes": [
            "Elapsed spans 1000 intervals from compute #128 to compute #1128 (1-based) on one compute thread, not one admit_prepared.",
            "Join, stop and close follow the timed interval. The observer polls concurrently without setting the timestamps.",
            "HOLD/ACK, fresh GRANT/resume and channel close are checked separately from the timed interval.",
            "This is a local CPU comparison only and does not predict Gooxi or mining performance.",
        ],
    }
    (work / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
