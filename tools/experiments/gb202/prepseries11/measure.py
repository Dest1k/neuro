#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import math
import platform
import re
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

TEXT_FIELDS = {"run", "mode", "kind", "result", "cache_a", "cache_b"}
IDENTITY_FIELDS = ("series", "index", "kind", "duplicates", "result", "cache_a", "cache_b")
TIMING_FIELDS = (
    "total_ns",
    "row_ns",
    "digest_ns",
    "from_cvs_ns",
    "hash_many_ns",
    "job_key_ns",
    "derive_ns",
    "keyed_ns",
    "b_pairs_ns",
    "b_fuse_ns",
)
COUNT_FIELDS = (
    "row_calls",
    "digest_calls",
    "dirty",
    "rehashed",
    "from_cvs_calls",
    "hash_many_calls",
    "hash_many_inputs",
    "job_key_calls",
    "derive_calls",
    "keyed_calls",
    "b_pairs_calls",
    "b_fuse_calls",
)


def execute(probe, mode, root, series, log):
    result = subprocess.run(
        [str(probe), mode, str(root), str(series)],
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


def load_rows(path, mode, series):
    with path.open(newline="") as source:
        reader = csv.DictReader(source)
        header = reader.fieldnames or []
        expected_fields = TEXT_FIELDS | set(TIMING_FIELDS) | set(COUNT_FIELDS) | {"series", "index", "duplicates"}
        if len(header) != len(expected_fields) or set(header) != expected_fields:
            raise RuntimeError(f"wrong CSV header in {path}")
        rows = list(reader)
    if len(rows) != series * 64 or series < 2:
        raise RuntimeError(f"wrong sample count or missing rollover in {path}")
    for offset, row in enumerate(rows):
        if None in row or None in row.values() or row["mode"] != mode or row["run"] != path.parent.name:
            raise RuntimeError(f"wrong run or malformed record in {path}")
        for field in row.keys() - TEXT_FIELDS:
            row[field] = int(row[field])
            if row[field] < 0:
                raise RuntimeError(f"negative {field} in {path}")
        ordinal, index = divmod(offset, 64)
        if (row["series"], row["index"]) != (ordinal, index):
            raise RuntimeError(f"missing or out-of-order attempt in {path} at {offset}")
        if row["duplicates"] > 63 or row["duplicates"] != rows[ordinal * 64]["duplicates"]:
            raise RuntimeError(f"inconsistent duplicate count in {path}")
        for field in ("result", "cache_a", "cache_b"):
            if field == "cache_b" and index:
                if row[field]:
                    raise RuntimeError(f"unexpected Bt sample in {path}")
            elif not re.fullmatch(r"[a-f0-9]{64}", row[field]):
                raise RuntimeError(f"missing or malformed {field} in {path}")
        if not index and row["cache_b"] != rows[0]["cache_b"]:
            raise RuntimeError(f"Bt changed within one job in {path}")
        if not row["total_ns"] or any(row[k] > row["total_ns"] for k in TIMING_FIELDS):
            raise RuntimeError(f"inconsistent timing in {path}")
        kind = row["kind"]
        expected = "steady" if row["index"] else ("rollover" if row["series"] else "cold")
        if kind != expected:
            raise RuntimeError(f"wrong sample classification in {path}")
        if row["job_key_calls"] != 1 or row["derive_calls"] != 1 or row["row_calls"] != 1:
            raise RuntimeError(f"missing ordinary donor calls in {path}")
        if kind != "cold" and row["b_pairs_calls"]:
            raise RuntimeError(f"unexpected B rebuild in {path}")
        if kind == "cold":
            if (row["from_cvs_calls"] != 1 or row["digest_calls"] or row["b_fuse_calls"] != 5120
                    or row["dirty"] or row["rehashed"] or row["b_pairs_calls"] != 1):
                raise RuntimeError(f"cold path attribution failed in {path}")
        elif kind == "steady":
            if (row["digest_calls"], row["dirty"], row["rehashed"], row["from_cvs_calls"],
                    row["b_fuse_calls"]) != (1, 4, 4, 0, 0):
                raise RuntimeError(f"steady path attribution failed in {path}")
        else:
            if row["digest_calls"] != 1 or row["dirty"] != 260 or row["b_fuse_calls"]:
                raise RuntimeError(f"rollover path attribution failed in {path}")
            expected_cvs = 1 if mode == "zerocv" else 0
            if row["from_cvs_calls"] != expected_cvs or row["from_cvs_ns"] > row["digest_ns"]:
                raise RuntimeError(f"prototype reset attribution failed in {path}")
            # Each distinct old row spans four chunks. The new row may overlap one.
            old_chunks = 4 * (64 - rows[offset - 1]["duplicates"])
            allowed = (4,) if mode == "zerocv" else (old_chunks, old_chunks + 4)
            if row["rehashed"] not in allowed:
                raise RuntimeError(f"invalid donor rehash count in {path}")
    return rows


def summarize(rows):
    result = {}
    for field in TIMING_FIELDS:
        result[field] = stats([row[field] for row in rows])
    for field in COUNT_FIELDS:
        result[field] = sum(row[field] for row in rows)
    result["digest_share_of_total"] = result["digest_ns"]["mean"] / result["total_ns"]["mean"]
    return result


def main():
    parser = argparse.ArgumentParser(description="Measure compact prepare rollover and a zero-CV prototype")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--series", type=int, default=8)
    args = parser.parse_args()
    if args.pairs < 1 or not 2 <= args.series <= 64:
        parser.error("pairs must be positive and series must be in [2,64] for rollover")
    probe = args.probe.resolve()
    if not probe.is_file():
        parser.error(f"missing probe: {probe}")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error(f"--work must be a new or empty directory: {work}")
    work.mkdir(parents=True, exist_ok=True)

    all_rows = []
    run_order = []
    paired_rollover = []
    identity_attempts = 0
    for pair in range(args.pairs):
        modes = ("baseline", "zerocv") if pair % 2 == 0 else ("zerocv", "baseline")
        run_order.append({"pair": pair, "modes": modes})
        current = {}
        for mode in modes:
            name = f"pair-{pair:02d}-{mode}"
            root = work / name
            execute(probe, mode, root, args.series, work / f"{name}.log")
            verification = json.loads((root / "verification.json").read_text())
            if (verification.get("schema") != "neuro.prepseries11.verification.v1" or
                    verification.get("passed") is not True or verification["mode"] != mode or
                    verification["series"] != args.series or
                    verification["attempts"] != args.series * 64 or
                    verification["zero_cv_resets"] != (args.series - 1 if mode == "zerocv" else 0) or
                    verification["duplicate_rows"] < 1):
                raise RuntimeError(f"verification failed in {name}: {verification}")
            current[mode] = load_rows(root / "samples.csv", mode, args.series)
            if sum(row["duplicates"] for row in current[mode][::64]) != verification["duplicate_rows"]:
                raise RuntimeError(f"duplicate count mismatch in {name}")
        for baseline, candidate in zip(current["baseline"], current["zerocv"]):
            for field in IDENTITY_FIELDS:
                if baseline[field] != candidate[field]:
                    raise RuntimeError(f"identity mismatch in pair {pair}, field {field}")
            identity_attempts += 1
        pair_result = {"pair": pair, "order": modes}
        for mode in modes:
            rollovers = [row["total_ns"] for row in current[mode] if row["kind"] == "rollover"]
            pair_result[f"{mode}_rollover_mean_ns"] = statistics.fmean(rollovers)
        pair_result["baseline_over_zerocv"] = (
            pair_result["baseline_rollover_mean_ns"] / pair_result["zerocv_rollover_mean_ns"]
        )
        paired_rollover.append(pair_result)
        all_rows.extend(current["baseline"])
        all_rows.extend(current["zerocv"])

    groups = defaultdict(list)
    for row in all_rows:
        groups[(row["mode"], row["kind"])].append(row)
    results = []
    for (mode, kind), rows in sorted(groups.items()):
        results.append({"mode": mode, "kind": kind, **summarize(rows)})
    lookup = {(item["mode"], item["kind"]): item for item in results}
    comparisons = []
    for kind in ("cold", "steady", "rollover"):
        baseline = lookup[("baseline", kind)]["total_ns"]["mean"]
        candidate = lookup[("zerocv", kind)]["total_ns"]["mean"]
        comparisons.append({
            "kind": kind,
            "baseline_mean_ns": baseline,
            "zerocv_mean_ns": candidate,
            "zerocv_minus_baseline_ns": candidate - baseline,
            "baseline_over_zerocv": baseline / candidate,
        })

    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()
    summary = {
        "schema": "neuro.prepseries11.measurement.v1",
        "source_revision_at_measurement": revision,
        "pearl_input_source_sha256": hashlib.sha256((root / "native/pearl/pearl_input.cpp").read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "probe_sha256": hashlib.sha256(probe.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "shape": [1536, 5120],
        "k": 4096,
        "cert_version": 3,
        "series_per_run": args.series,
        "attempts_per_series": 64,
        "pairs": args.pairs,
        "run_order": run_order,
        "identity_attempts_compared": identity_attempts,
        "identity_fields": IDENTITY_FIELDS,
        "results": results,
        "comparisons": comparisons,
        "paired_rollover": paired_rollover,
        "paired_rollover_ratio": stats([item["baseline_over_zerocv"] for item in paired_rollover]),
        "zerocv_faster_pairs": sum(item["baseline_over_zerocv"] > 1 for item in paired_rollover),
        "notes": [
            "The probe calls prepare_zero_b directly; coordinator, ledger, gate, panel_for and GPU are outside the measured interval.",
            "Candidate from_cvs_ns is nested inside candidate digest_ns on rollover; component durations must not be summed blindly.",
            "Zero-CV initialization happens during the cold call; rollover measurements use a warm zero-CV cache.",
            "Full cached signal and independently recomputed commitments are checked outside the measured interval.",
        ],
    }
    destination = work / "summary.json"
    destination.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "summary": str(destination),
        "identity_attempts_compared": identity_attempts,
        "zerocv_faster_pairs": summary["zerocv_faster_pairs"],
        "comparisons": comparisons,
    }, indent=2))


if __name__ == "__main__":
    main()
