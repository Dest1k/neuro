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

METRICS = {
    "grant4_to_read_ns": ("grant4", "read4"),
    "read4_to_compute_ns": ("read4", "compute65"),
    "grant4_to_compute_ns": ("grant4", "compute65"),
    "grant6_to_read_ns": ("grant6", "read6"),
    "read6_to_compute_ns": ("read6", "compute66"),
    "grant6_to_compute_ns": ("grant6", "compute66"),
    # Preserve the original two ACK columns. They end at the stream capture
    # before forwarding, between the NDRAIN2 stamp and controller receipt.
    "hold3_to_ack_ns": ("hold3", "ack3"),
    "hold5_to_ack_ns": ("hold5", "ack5"),
    "hold3_to_compute_ns": ("hold3", "compute65"),
    "hold5_to_compute_ns": ("hold5", "compute66"),
    "hold3_to_drain_ns": ("hold3", "drain3"),
    "hold5_to_drain_ns": ("hold5", "drain5"),
    "hold3_to_received_ns": ("hold3", "received3"),
    "hold5_to_received_ns": ("hold5", "received5"),
    "hold3_to_dir_ns": ("hold3", "dir_return"),
    "dir_to_received3_ns": ("dir_return", "received3"),
    "received3_to_grant4_ns": ("received3", "grant4"),
    "received5_to_grant6_ns": ("received5", "grant6"),
    "read4_to_admit_ns": ("read4", "admit4"),
    "admit4_to_compute_ns": ("admit4", "compute65"),
    "read6_to_admit_ns": ("read6", "admit6"),
    "admit6_to_compute_ns": ("admit6", "compute66"),
    "hold3_to_compute66_ns": ("hold3", "compute66"),
    "quiet3_cpu_ns": ("quiet_cpu_0", "quiet_cpu_1"),
    "quiet5_cpu_ns": ("quiet_cpu_2", "quiet_cpu_3"),
}


STAGE_METRICS = {
    "hold3_to_claim_start_ns": ("hold3", "claim_start"),
    "claim_ns": ("claim_start", "claim_return"),
    "claim_to_dir_entry_ns": ("claim_start", "dir_entry"),
    "dir_fsync_ns": ("dir_entry", "dir_return"),
    "dir_to_claim_return_ns": ("dir_return", "claim_return"),
    "claim_return_to_received3_ns": ("claim_return", "received3"),
}


def execute(probe, mode, root, log, initial=None):
    cmd = [str(probe), mode, str(root)]
    if initial is not None:
        cmd.append(str(initial))
    result = subprocess.run(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=45, check=False)
    log.write_text(result.stdout)
    if result.returncode:
        raise RuntimeError(f"probe failed ({result.returncode}): {log}: {result.stdout.strip()}")


def stats(values):
    ordered = sorted(values)
    return {"count": len(ordered), "mean": statistics.fmean(ordered),
            "median": statistics.median(ordered),
            "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
            "min": ordered[0], "max": ordered[-1]}


DEFER_METRICS = {
    # CPU of all process threads, from just before HOLD3 to the end of the second pause.
    "hold3_through_quiet5_cpu_ns": ("before_hold_cpu", "quiet_cpu_3"),
    "compute65_to_hold5_ns": ("compute65", "hold5"),
}


def validate(root, mode, staged=None, deferred=None):
    r = json.loads((root / "result.json").read_text())
    schema = "neuro.rollwake15.result.v1" if staged is None else "neuro.stagehold28.result.v1"
    if deferred is not None:
        schema = "neuro.stagedefer30.result.v1"
    if r["schema"] != schema or r["mode"] != mode:
        raise ValueError(f"wrong result in {root}")
    if mode not in ("hold", "lost") or any(type(value) is not int
            for key, value in r.items() if key not in {"schema", "mode"}):
        raise ValueError(f"unknown mode or non-integer field in {root}")
    # GRANT 2 and channel close have no pre-write timestamps in the probe.
    # In the loss case receipt of ACK 3 plus the requested sleep is a lower
    # bound on closure. Do not report a latency relative to that bound.
    commands = {2: (0, 0, 1000), 3: (r["hold3"], 0, 0)}
    snapshots = {1: 0, 3: 64 * 61440}
    after_pause = r["received3"] + 25_000_000
    if mode == "hold":
        commands.update({4: (r["grant4"], 0, 1000), 5: (r["hold5"], 0, 0), 6: (r["grant6"], 0, 1000)})
        snapshots[5] = 65 * 61440
    raw = (root / "events.log").read_bytes()
    events, actual = _record_bytes(raw, commands, generation="0123456789abcdef0123456789abcdef",
                                   shutdown_ns=after_pause if mode == "lost" else None)
    lines = raw.splitlines()
    if (events.keys() != commands.keys() or actual != snapshots
            or len(lines) != (6 if mode == "hold" else 4)):
        raise ValueError(f"incomplete event sequence or wrong tile count in {root}")
    seen, admit, _, done, drain = events[3]
    if staged is None:
        publication = done <= r["file_entry"] <= r["hold3"] <= r["file_return"] <= r["dir_entry"]
    else:
        fallback = int(staged and not (deferred and mode == "lost"))
        if (r["staged"], r["matches"], r["fallbacks"]) != (int(staged), int(staged), fallback):
            raise ValueError(f"wrong publication mode in {root}")
        publication = (done <= r["claim_entry"] <= r["hold3"] <= r["claim_start"] <= r["dir_entry"]
                       and r["dir_return"] <= r["claim_return"] <= seen)
    if not (events[2][0] <= admit <= done and publication
            and r["dir_entry"] <= r["dir_return"] <= seen <= drain <= r["ack3"] <= r["received3"]
            and 0 <= r["quiet_cpu_0"] <= r["quiet_cpu_1"] and r["series"] == 2 and r["permit_result"] == 0):
        raise ValueError(f"inconsistent first HOLD or journal in {root}")
    if deferred is not None:
        if (staged is not True or r["deferred"] != int(deferred)
                or r["forecasts"] != 1 + fallback or not 0 <= r["before_hold_cpu"] <= r["quiet_cpu_0"]):
            raise ValueError(f"wrong forecast count, CPU or mode in {root}")
        created = r["second_created"]
        if not deferred:
            in_phase = r["claim_start"] <= created <= r["claim_return"]
        elif mode == "lost":
            in_phase = created == 0
        else:
            in_phase = r["compute65"] <= created <= r["hold5"]
        if not in_phase:
            raise ValueError(f"second forecast launched out of phase in {root}")
    if mode == "lost":
        if (r["calls"], r["attempts"], r["inference_duty"], r["forced_calls"], r["admit_calls"],
                r["cancelled"], r["drops"], r["next_index"]) != (64, 64, -1, 1, 64, 0, 2, 0):
            raise ValueError(f"wrong channel loss counts in {root}")
        if (not lines[-1].startswith(b"NPIPE1 CLOSED ") or r["quiet_cpu_2"] != -1 or r["quiet_cpu_3"] != -1
                or any(r[k] for k in ("grant4", "read4", "compute65", "hold5", "ack5", "received5",
                                      "grant6", "read6", "compute66"))):
            raise ValueError(f"missing channel closure or stale grant in {root}")
        return r

    cancelled = r["cancelled"]
    if cancelled not in (0, 1) or (
            r["calls"], r["attempts"], r["next_index"], r["forced_calls"], r["inference_duty"],
            r["admit_calls"], r["drops"]) != (66, 66, 2 + cancelled, 2, 1000, 66 + cancelled, 3):
        raise ValueError(f"wrong repeated-HOLD counts in {root}")
    seen5, admit5, submit5, done5, drain5 = events[5]
    if not (after_pause <= r["grant4"] <= r["read4"] <= events[4][1] == admit5
            <= submit5 <= r["compute65"] <= events[4][0] == done5
            <= r["hold5"] <= seen5 <= drain5 <= r["ack5"] <= r["received5"]
            and r["received5"] + 25_000_000 <= r["grant6"] <= r["read6"] <= events[6][1]
            <= r["compute66"] <= events[6][0]
            and r["quiet_cpu_1"] <= r["quiet_cpu_2"] <= r["quiet_cpu_3"]):
        raise ValueError(f"inconsistent repeated HOLD or resume in {root}")
    r.update(drain3=drain, drain5=drain5, admit4=events[4][1], admit6=events[6][1])
    metrics = METRICS if staged is None else METRICS | STAGE_METRICS
    if deferred is not None:
        metrics = metrics | DEFER_METRICS
    for key, (begin, end) in metrics.items():
        r[key] = r[end] - r[begin]
    r["quiet_cpu_ns"] = r["quiet3_cpu_ns"] + r["quiet5_cpu_ns"]
    return r


def write_csv(path, groups, run_order, metrics):
    # Publish only durations, counters and the original pair order.
    counters = ("calls", "attempts", "cancelled", "drops", "forced_calls", "permit_result",
                "admit_calls", "inference_duty", "series", "next_index")
    if "claim_ns" in metrics:
        counters += ("staged", "matches", "fallbacks")
    if "hold3_through_quiet5_cpu_ns" in metrics:
        counters += ("deferred", "forecasts")
    columns = [*counters, *metrics, "quiet_cpu_ns"]
    with path.open("x", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["pair", "variant", *columns])
        for plan in run_order:
            pair = plan["pair"]
            for variant in plan["variants"]:
                row = groups[variant][pair]
                writer.writerow([pair, variant, *(row[key] for key in columns)])


def main():
    parser = argparse.ArgumentParser(description="Compare pipe wake or journal staging across paired HOLD trials")
    parser.add_argument("--probe-off", type=Path, required=True)
    parser.add_argument("--probe-on", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=12)
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--stage-hold", action="store_true",
                            help="compare journal staging with identical wake settings at the claim barrier")
    comparison.add_argument("--stage-defer", action="store_true",
                            help="stage in both builds, compare immediate vs first-miss start")
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    probes = {"off": args.probe_off.resolve(), "on": args.probe_on.resolve()}
    for probe in probes.values():
        if not probe.is_file():
            parser.error(f"missing probe: {probe}")
    digests = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in probes.items()}
    if digests["on"] == digests["off"]:
        parser.error("OFF and ON must be different builds")
    work = args.work.resolve()
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        parser.error(f"--work must be new or empty: {work}")
    work.mkdir(parents=True, exist_ok=True)

    use_claim = args.stage_hold or args.stage_defer

    def checked(root, mode, variant):
        if args.stage_defer:
            return validate(root, mode, staged=True, deferred=variant == "on")
        return validate(root, mode, variant == "on" if args.stage_hold else None)

    def seed(name):
        if not use_claim:
            return None
        path = work / name
        subprocess.run([str(probes["off"]), "init", str(path)], timeout=15, check=True)
        return path

    def check_pair(name):
        if not use_claim:
            return
        left, right = (work / f"{name}-{v}" / "ledger.bin" for v in ("off", "on"))
        if left.read_bytes() != right.read_bytes():
            raise ValueError(f"unmatched terminal journals for {name}")

    metrics = METRICS | STAGE_METRICS if use_claim else METRICS
    if args.stage_defer:
        metrics = metrics | DEFER_METRICS
    groups = defaultdict(list)
    run_order = []
    for pair in range(args.pairs):
        variants = ("off", "on") if pair % 2 == 0 else ("on", "off")
        run_order.append({"pair": pair, "variants": variants})
        initial = seed(f"seed-{pair:02d}")
        for variant in variants:
            name = f"hold-{pair:02d}-{variant}"
            root = work / name
            execute(probes[variant], "hold", root, work / f"{name}.log", initial)
            row = checked(root, "hold", variant)
            groups[variant].append(row)
        check_pair(f"hold-{pair:02d}")
    losses = {}
    initial = seed("seed-loss")
    for variant, probe in probes.items():
        root = work / f"lost-{variant}"
        execute(probe, "lost", root, work / f"lost-{variant}.log", initial)
        losses[variant] = checked(root, "lost", variant)

    check_pair("lost")
    for variant, probe in probes.items():
        if hashlib.sha256(probe.read_bytes()).hexdigest() != digests[variant]:
            raise RuntimeError(f"{variant} probe changed during the experiment")
    results = []
    for variant, rows in sorted(groups.items()):
        results.append({"variant": variant, "count": len(rows),
                        "cancelled": sum(row["cancelled"] for row in rows),
                        "next_indices": sorted({row["next_index"] for row in rows}),
                        "metrics": {name: stats([row[name] for row in rows]) for name in (*metrics, "quiet_cpu_ns")}})
    comparisons = {}
    for metric in (*metrics, "quiet_cpu_ns"):
        comparisons[metric] = stats([on[metric] - off[metric] for on, off in zip(groups["on"], groups["off"], strict=True)])
    root = Path(__file__).resolve().parents[4]
    revision = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                              stdout=subprocess.PIPE, text=True).stdout.strip()
    summary = {
        "schema": "neuro.rollwake15.measurement.v1",
        "source_revision_at_measurement": revision,
        "inference_gate_source_sha256": hashlib.sha256((root / "native/host/inference_gate.cpp").read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256(Path(__file__).with_name("probe.cpp").read_bytes()).hexdigest(),
        "measure_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "probe_off_sha256": digests["off"],
        "probe_on_sha256": digests["on"],
        "pairs": args.pairs,
        "run_order": run_order,
        "quiet_hold_ms_per_period": 25,
        "quiet_periods_per_run": 2,
        "results": results,
        "paired_on_minus_off_ns": comparisons,
        "channel_loss": {variant: {"calls": row["calls"], "inference_duty": row["inference_duty"]}
                         for variant, row in losses.items()},
        "notes": [
            "Use the same production sources and forced rollover refresh in both builds. Change NEURO_PIPE_WAKE only.",
            "quiet_cpu_ns is process user+system CPU across two controller-sleeping 25 ms HOLD periods.",
            "The original hold*_to_ack_ns fields stop before forwarding. Use hold*_to_received_ns for receipt.",
            "All GRANT intervals start immediately before writing the command to the pipe.",
            "Check CMake build flags independently. The probe result does not encode the wake option.",
        ],
    }
    if use_claim:
        summary["schema"] = "neuro.stagehold28.measurement.v1"
        summary["notes"][0] = "Switch staging only. Both variants receive HOLD at the same claim barrier."
        summary["notes"][-1] = "The gate, wake mode, proof mode and forced rollover refresh must be identical."
        summary["claim_source_sha256"] = hashlib.sha256(Path(__file__).with_name("claim.inc").read_bytes()).hexdigest()
    if args.stage_defer:
        summary["schema"] = "neuro.stagedefer30.measurement.v1"
        summary["notes"][0] = "Off starts in claim. On starts after the first covered miss. Both stage."
        for variant, row in losses.items():
            summary["channel_loss"][variant].update(
                {k: row[k] for k in ("forecasts", "matches", "fallbacks", "next_index")})
        inc = Path(__file__).resolve().parents[1] / "stagefile18" / "defer.inc"
        summary["defer_source_sha256"] = hashlib.sha256(inc.read_bytes()).hexdigest()
    (work / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    write_csv(work / "pairs.csv", groups, run_order, metrics)
    print(json.dumps({"summary": str(work / "summary.json"), "comparisons": comparisons}, indent=2))


if __name__ == "__main__":
    main()
