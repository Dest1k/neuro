#!/usr/bin/env python3
"""Offline check of six bench_panel_rate reports in B C T T C B order.

B = batch, C = controlled pipe, T = C with attempt timing. One GPU index,
six seconds per launch, two seconds of warmup. No miner or CUDA invocation.
The summaries do not establish physical UUID, chronology or grant continuity.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from attempt_profile import CPU, GPU, ISSUE, STRIDE, WARMUP

KIT = "ef5c7ddaecd6c14ce4a010169d761cd7eb58680ed315bad6463efc31e1f95a95"
ORDER = "BCTTCB"
TILES = 1536 * 5120 // 128
MAC = TILES * 128 * 4096


def check(ok, label):
    if not ok:
        raise ValueError(label)


def integer(value, label, minimum=0):
    check(type(value) is int and value >= minimum, label)
    return value


def number(value, label):
    check(type(value) in (float, int) and math.isfinite(value) and value >= 0, label)
    return value


def same(actual, expected, label):
    check(math.isclose(number(actual, label), expected, rel_tol=1e-12), label)


def spans(group, field, keys):
    values = group[field]
    check(type(values) is dict and set(values) == set(keys), field)
    for key in keys:
        number(values[key], field + "." + key)
    return values


def profile(data, attempts, elapsed):
    # Fresh series, 64 attempts per seed. The first recorded attempt after
    # warmup is both a rollover and an event sample. No hits at this target.
    n = attempts - WARMUP
    check(n > 0, "NSTEP attempts")
    events = 1 + (n - 1) // STRIDE
    rollovers = 1 + (n - 1) // 64
    both = 1 + (n - 1) // (64 * STRIDE)
    counts = {(False, False): n - events - rollovers + both, (False, True): rollovers - both,
              (True, False): events - both, (True, True): both}
    expected = {key: count for key, count in counts.items() if count}
    last = ((n - 1) % STRIDE == 0, (n - 1) % 64 == 0)
    for key, value in (("measured", n), ("event_samples", events),
                       ("warmup_attempts", WARMUP), ("stride", STRIDE)):
        check(integer(data[key], key) == value, key)
    groups = data["groups"]
    check(type(groups) is list and len(groups) == len(expected), "NSTEP groups")
    gap_us = 0.
    host, issue, stream = (dict.fromkeys(keys, 0.) for keys in (CPU, ISSUE, GPU))
    for group in groups:
        key = (group["events"], group["rollover"])
        check(all(type(flag) is bool for flag in key) and group["hit"] is False, "NSTEP flags")
        count = integer(group["count"], "NSTEP count", 1)
        check(count == expected.pop(key, None), "NSTEP group count")
        gaps = integer(group["gap_count"], "gap count")
        check(gaps == count - int(key == last), "NSTEP last gap")
        if gaps:
            gap_us += gaps * number(group["mean_gap_us"], "gap duration")
        else:
            check(group["mean_gap_us"] is None, "missing gap should be null")
        cpu = spans(group, "mean_host_us", CPU)
        calls = spans(group, "mean_issue_us", ISSUE)  # This KIT emits NSTEP2.
        check(calls["read_frame"] <= cpu["admission"] and cpu["callback"] > 0 and
              0 < math.fsum(calls[k] for k in ISSUE[1:]) <= cpu["callback"] + 1e-9, "issue spans")
        for totals, values in ((host, cpu), (issue, calls)):
            for name in totals:
                totals[name] += count * values[name]
        if key[0]:
            gpu = spans(group, "mean_stream_us", GPU)
            check(gpu["fullk"] > 0 and gpu["winner"] == 0, "CUDA event samples")
            for name in stream:
                stream[name] += count * gpu[name]
        else:
            check(group["mean_stream_us"] is None, "unsampled CUDA stage")
    check(max(sum(host.values()), host["callback"] + gap_us) <= elapsed * 1e6 + 1e-6,
          "NSTEP host time exceeds whole process")
    return dict(warmup_attempts=WARMUP, measured=n, event_samples=events, stride=STRIDE,
                mean_host_us={k: v / n for k, v in host.items()},
                mean_issue_us={k: v / n for k, v in issue.items()},
                mean_stream_us={k: v / events for k, v in stream.items()},
                mean_gap_us=gap_us / (n - 1) if n > 1 else None)


def rate(row, seconds):
    attempts = integer(row["attempts"], "attempts", 1)
    check(integer(row["checked_tiles"], "tiles") == TILES * attempts, "tiles per attempt")
    th_s = attempts * MAC / 1e12 / seconds
    same(row["th_s"], th_s, "TH/s")
    return dict(attempts=attempts, seconds=seconds, th_s=th_s)


def sample(report, mode):
    check(report["executable_sha256"] == KIT and report["pool_acceptance_checked"] is False, "KIT or pool")
    check(integer(report["device"], "device") == 0, "GPU index")
    check(type(report["samples"]) is list and len(report["samples"]) == 1, "one sample per report")
    row = report["samples"][0]
    batch = mode == "B"
    for obj in (report, row):
        check(obj["batch"] is batch and obj["controlled"] is (not batch)
              and obj["pipe"] is (not batch), "mode")
        check(integer(obj["rows"], "rows") == 1536, "compact rows")
    check(integer(row["cols"], "cols") == 5120 and
          integer(row["configured_seconds"], "seconds") == 6, "shape or duration")
    elapsed = number(row["job_seconds"], "job_seconds")
    check(0 < elapsed <= 12, "invalid elapsed time")
    wall = rate(row, elapsed)
    same(row["attempts_s"], wall["attempts"] / elapsed, "attempts/s")
    same(row["configured_th_s"], wall["attempts"] * MAC / 6e12, "configured TH/s")
    medians = report["median_wall_th_s"]
    check(type(medians) is dict and set(medians) == {"5120"}, "wall median")
    same(medians["5120"], wall["th_s"], "wall median")
    steady = row["steady"]
    start, end = (number(steady[k], k) for k in ("start_s", "end_s"))
    check(integer(steady["warmup_seconds"], "warmup") == 2 and
          2 <= start <= 2.25 and 5.75 <= end < 6 and end <= elapsed, "steady bounds")
    same(steady["seconds"], end - start, "steady seconds")
    points = integer(steady["samples"], "progress samples", 2)
    result = dict(mode=mode, wall=wall, steady=rate(steady, steady["seconds"]))
    result["steady"].update(start_s=start, end_s=end, samples=points)
    check(result["steady"]["attempts"] <= wall["attempts"], "steady exceeds wall")
    if batch:
        check("pipe_sequence" not in row and "pipe_closed_at_exit" not in row, "pipe on batch")
    else:
        check(steady["seconds"] <= .25 * (points - 1), "insufficient progress coverage")
        result["pipe_sequence"] = integer(row["pipe_sequence"], "pipe sequence", 2)
        closed = row["pipe_closed_at_exit"]
        check(type(closed) is bool, "pipe status")
        result["pipe_closed_at_exit"] = closed  # A clean exit can race the last heartbeat.
    check(("timing" in row) == (mode == "T"), "unexpected or missing timing")
    if mode == "T":
        result["nstep_after_attempt_warmup"] = profile(row["timing"], wall["attempts"], elapsed)
    return result


def unique_keys(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate JSON key")
    return result


def compare(paths):
    check(len(paths) == len(ORDER), "expected six reports")
    runs, seen = [], set()
    for i, (path, mode) in enumerate(zip(paths, ORDER), 1):
        try:
            raw = Path(path).read_bytes()
            data = json.loads(raw, object_pairs_hook=unique_keys)
            item = sample(data, mode)
            identity = json.dumps(data, sort_keys=True, allow_nan=False)
            check(identity not in seen, "duplicate report")
            seen.add(identity)
            runs.append(dict(position=i, sha256=hashlib.sha256(raw).hexdigest(), **item))
        except (KeyError, TypeError, OverflowError, ValueError, OSError) as exc:
            detail = "duplicate JSON key" if str(exc) == "duplicate JSON key" else "invalid report"
            raise ValueError(f"input {i} ({mode}) {detail}") from exc
    pairs = []
    for triplet in (runs[:3], runs[3:]):
        by_mode = {run["mode"]: run for run in triplet}
        pair = dict(order="".join(by_mode))
        for window in ("wall", "steady"):
            rates = {mode: run[window]["th_s"] for mode, run in by_mode.items()}
            pair[window] = {f"{a}/{b}": rates[a] / rates[b] for a, b in ("CB", "TC", "TB")}
        pairs.append(pair)
    return dict(order=ORDER, device=0, executable_sha256=KIT, mac_per_attempt=MAC,
                pool_acceptance_checked=False, runs=runs, paired_ratios=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs=6)
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.reports), allow_nan=False, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
