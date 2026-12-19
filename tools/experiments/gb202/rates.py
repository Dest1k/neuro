#!/usr/bin/env python3
"""Offline check of six bench_panel_rate reports in B C T T C B order.

B = batch, C = controlled pipe, T = C with attempt timing. One GPU index,
six seconds per launch, two seconds of warmup. No miner or CUDA invocation.
The summaries do not establish physical UUID, chronology or grant continuity.
For one uninterrupted operator series supply --archive and --archive-sha256
from an independent source. Reports must be the exact six stdout files. This
binds recorded timestamps, observations and exits, not continuous hardware
coverage, the actual UUID behind a mapping, or permission to run.
"""
import argparse
import base64
import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from attempt_profile import CPU, GPU, ISSUE, STRIDE, WARMUP

KIT = "ef5c7ddaecd6c14ce4a010169d761cd7eb58680ed315bad6463efc31e1f95a95"
STAGES = ("b1", "c1", "t1", "t2", "c2", "b2")
ORDER = "".join(name[0].upper() for name in STAGES)
GROUP_ORDER = ((False, False), (False, True), (True, False), (True, True))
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
    parsed = {}
    for group in groups:
        key = (group["events"], group["rollover"])
        check(all(type(flag) is bool for flag in key) and group["hit"] is False, "NSTEP flags")
        count = integer(group["count"], "NSTEP count", 1)
        check(count == expected.pop(key, None), "NSTEP group count")
        gaps = integer(group["gap_count"], "gap count")
        check(gaps == count - int(key == last), "NSTEP last gap")
        if gaps:
            number(group["mean_gap_us"], "gap duration")
        else:
            check(group["mean_gap_us"] is None, "missing gap should be null")
        cpu = spans(group, "mean_host_us", CPU)
        calls = spans(group, "mean_issue_us", ISSUE)  # This KIT emits NSTEP2.
        check(calls["read_frame"] <= cpu["admission"] and cpu["callback"] > 0 and
              0 < math.fsum(calls[k] for k in ISSUE[1:]) <= cpu["callback"] + 1e-9, "issue spans")
        gpu = None
        if key[0]:
            gpu = spans(group, "mean_stream_us", GPU)
            check(gpu["fullk"] > 0 and gpu["winner"] == 0, "CUDA event samples")
        else:
            check(group["mean_stream_us"] is None, "unsampled CUDA stage")
        parsed[key] = dict(
            events=key[0], rollover=key[1], count=count, gap_count=gaps,
            mean_gap_us=group["mean_gap_us"],
            mean_host_us={name: cpu[name] for name in CPU},
            mean_issue_us={name: calls[name] for name in ISSUE},
            mean_stream_us={name: gpu[name] for name in GPU} if gpu is not None else None)
    check(not expected, "NSTEP groups")
    gap_us = 0.
    host, issue, stream = (dict.fromkeys(keys, 0.) for keys in (CPU, ISSUE, GPU))
    breakdown = []
    # Canonical events x rollover order makes the breakdown independent of
    # the input record order. Kept dictionaries are separate: nested host
    # stages and issue spans must not be added together into one total.
    for key in GROUP_ORDER:
        item = parsed.get(key)
        if item is None:
            breakdown.append(dict(events=key[0], rollover=key[1], count=0, gap_count=0,
                                  mean_host_us=None, mean_issue_us=None,
                                  mean_stream_us=None, mean_gap_us=None))
            continue
        breakdown.append(item)
        count, gaps = item["count"], item["gap_count"]
        if gaps:
            gap_us += gaps * item["mean_gap_us"]
        for totals, values in ((host, item["mean_host_us"]),
                               (issue, item["mean_issue_us"])):
            for name in totals:
                totals[name] += count * values[name]
        if key[0]:
            gpu = item["mean_stream_us"]
            for name in stream:
                stream[name] += count * gpu[name]
    check(max(sum(host.values()), host["callback"] + gap_us) <= elapsed * 1e6 + 1e-6,
          "NSTEP host time exceeds whole process")
    # Signed rollover effect within each events stratum: true minus false.
    # The weighted contribution uses only that stratum's true count and
    # divides by every measured attempt in the T window.  Host stages are
    # kept separate from nested issue, gap and CUDA intervals.
    rollover_effect = []
    for events_flag in (False, True):
        baseline = parsed.get((events_flag, False))
        rollover = parsed.get((events_flag, True))
        baseline_count = baseline["count"] if baseline is not None else 0
        rollover_count = rollover["count"] if rollover is not None else 0
        if baseline is not None and rollover is not None:
            delta = {}
            contribution = {}
            for name in CPU:
                delta[name] = rollover["mean_host_us"][name] - baseline["mean_host_us"][name]
                contribution[name] = delta[name] * rollover_count / n
        else:
            delta = {name: None for name in CPU}
            contribution = {name: None for name in CPU}
        rollover_effect.append(dict(
            events=events_flag,
            rollover_false_count=baseline_count,
            rollover_true_count=rollover_count,
            delta_mean_host_us=delta,
            contribution_us_per_measured_attempt=contribution))
    return dict(warmup_attempts=WARMUP, measured=n, event_samples=events, stride=STRIDE,
                mean_host_us={k: v / n for k, v in host.items()},
                mean_issue_us={k: v / n for k, v in issue.items()},
                mean_stream_us={k: v / events for k, v in stream.items()},
                mean_gap_us=gap_us / (n - 1) if n > 1 else None, groups=breakdown,
                rollover_host_effect=rollover_effect)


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


def _mono(stamp):
    check(type(stamp) is list and len(stamp) == 2, "operator timestamp")
    number(stamp[0], "wall clock")
    return integer(stamp[1], "monotonic ns", 1)


def _bind_series(runs, raw, expected):
    """Check the operator's BCT tags and attachments. Never expose private rows."""
    from experiments.gb202.thermal import check_scans

    check(hashlib.sha256(raw).hexdigest() == expected, "archive checksum")
    doc = json.loads(raw, object_pairs_hook=unique_keys)
    tags, files = doc["tags"], doc["files"]
    # Outer rc can be null. The six command exits are in their own .end tags.
    check(doc["rc"] is None or integer(doc["rc"], "archive rc") == 0, "archive exit")
    check(not {"failure", "-post.failure", "abort", "revoked"}.intersection(tags)
          and tags["series"]["order"] == list(STAGES), "interrupted or unexpected series")
    check({key for key in tags if key.startswith("-")} ==
          {f"-{s}.{k}" for s in STAGES for k in ("start", "end", "clear")}, "command tags")
    check({key for key in files if key.startswith("-")} ==
          {f"-{s}.{k}" for s in STAGES for k in ("stdout", "stderr")}, "command output")
    scope = ("enter", "hold", "ready", "go", "granted", "post", "release")
    inv = tags["enter"]["inv"]
    check(re.fullmatch("[0-9a-f]{32}", inv) and all(tags[k]["inv"] == inv for k in scope)
          and tags["enter"]["op"] == "live", "operator invocation")
    ready, mapping, complete = tags["ready"], tags["mapping"], tags["complete"]
    check(ready["devices"] == [0] and ready["guarded"] == list(range(4))
          and all(type(v) is int for v in ready["devices"] + ready["guarded"])
          and integer(mapping["ordinal"], "ordinal") == 0
          and re.fullmatch("[0-9a-f]{64}", mapping["uuid_sha"]), "device mapping")
    for obj, field in ((ready, "foreign"), (complete, "incoming"), (complete, "unknown")):
        check(integer(obj[field], field) == 0, "unexpected demand")
    origin = _mono(ready["t"])
    until = number(ready["end"], "operator deadline")

    def within_grant(stamp):
        mono = _mono(stamp)
        elapsed = (mono - origin) / 1e9
        # Same VM and tolerance as thermal.wall. Both clocks must fit the
        # grant, even when a wall-clock adjustment crosses the deadline.
        check(stamp[0] < until and elapsed < until - ready["t"][0]
              and abs(stamp[0] - ready["t"][0] - elapsed) < .01, "grant clock")
        return mono

    timeline = [within_grant(tags[k]["t"]) for k in (*scope[:5], "mapping", "series")]
    series = previous = timeline[-1]
    clear = within_grant(tags["clear"])
    timeline += [clear, within_grant(complete["t"]), _mono(tags["post"]["t"]), _mono(tags["release"]["t"])]
    check(timeline == sorted(timeline) and clear - series < 74_000_000_000, "series time")

    def attachment(name):
        entry = files[name]
        data = base64.b64decode(entry["data"], validate=True)
        check(hashlib.sha256(data).hexdigest() == entry["sha"], "attachment checksum")
        return data

    def scans(name):
        data = attachment(name)
        check(data.endswith(b"\n"), "truncated scan")
        return [json.loads(line, object_pairs_hook=unique_keys) for line in data.splitlines()]

    nv, freq, contexts = map(scans, (".nv", ".freq", ".ctx"))
    check_scans(nv, 3)  # Also rejects the operator's abort record.
    check_scans(contexts, 2)
    last_clock = timeline[0]
    for row, clock in zip(nv, freq, strict=True):
        # .nv[2] is stock miner frozen state (absent when stopped).
        # .freq[2] is the GPU0 clock query return code, not an ordinal.
        check(row[2] is None or integer(row[2], "stock state") == 0, "stock state")
        check(type(clock) is list and len(clock) == 4 and last_clock <= row[0]
              and row[1] <= integer(clock[0], "clock") <= integer(clock[1], "clock") <= timeline[-1]
              and integer(clock[2], "clock rc") == 0 and integer(clock[3], "SM MHz", 1) < 2**32-1,
              "clock scan")
        last_clock = clock[1]
    occupied = sum(cards[0] is not None for _, _, cards in contexts)
    check(all(cards[1:] == [None] * 3 for _, _, cards in contexts), "other GPU")
    count, identities, last_birth = 0, set(), 0
    for stage, run in zip(STAGES, runs, strict=True):
        key = "-" + stage
        start, end, done = (tags[key + suffix] for suffix in (".start", ".end", ".clear"))
        begin, exit_ns, finished = map(within_grant, (start, end["end"], done["t"]))
        check(start == end["start"] and previous < begin < exit_ns <= finished <= clear
              and run["wall"]["seconds"] * 1e9 <= exit_ns - begin
              and finished - begin < 11_000_000_000, "command time")
        check(any(begin <= row[0] and clock[1] <= exit_ns for row, clock in zip(nv, freq)),
              "board and clock scans")
        check(integer(end["rc"], "exit") == 0 and not attachment(key + ".stderr")
              and end["err"] == files[key + ".stderr"]["sha"]
              and 1 <= len(attachment(key + ".stdout")) <= 500000
              and end["out"] == files[key + ".stdout"]["sha"] == run["sha256"], "command report")
        # .clear is saved only after Trial.finish. Cross-check the sampled child
        # against it and the final unconditional empty scan after parent exit.
        pid = integer(done["pid"], "child", 1)
        check(integer(end["pid"], "parent", 1) == integer(done["ppid"], "ppid", 1) != pid
              and last_birth <= integer(done["parent_birth"], "parent birth", 1)
              <= integer(done["birth"], "birth", 1),
              "observed process")
        last_birth = done["birth"]
        for identity in ((pid, done["birth"]), (done["ppid"], done["parent_birth"])):
            check(identity not in identities, "reused process")
            identities.add(identity)
        block = [(lo, hi, cards[0]) for lo, hi, cards in contexts if begin <= lo <= hi <= finished]
        active = [i for i, (_, _, card) in enumerate(block) if card is not None]
        n = integer(done["observed"], "observations", 2)
        check(len(active) == n and active[-1] - active[0] + 1 == n
              and all(block[i][1] <= exit_ns and len(block[i][2]) == 2
                      and integer(block[i][2][0], "context pid") == pid
                      for i in active)
              and block[-1][0] >= exit_ns and block[-1][2] is None, "context lifetime")
        count += n
        previous = finished
    check(count == occupied, "context outside command")
    return {"archive_sha256": expected, "completed_runs": len(runs), "gpu0_observations": count}


def compare(paths, *, archive=None, archive_sha256=None):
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
    result = {"order": ORDER, "device": 0, "executable_sha256": KIT, "mac_per_attempt": MAC,
              "pool_acceptance_checked": False, "runs": runs, "paired_ratios": pairs}
    if archive is not None or archive_sha256 is not None:
        try:
            result["operator_series"] = _bind_series(runs, Path(archive).read_bytes(), archive_sha256)
        except (KeyError, TypeError, IndexError, OverflowError, ValueError, OSError, RecursionError) as exc:
            raise ValueError("invalid or incomplete operator archive") from exc
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs=6)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--archive-sha256")
    args = parser.parse_args()
    try:
        result = compare(args.reports, archive=args.archive, archive_sha256=args.archive_sha256)
        print(json.dumps(result, allow_nan=False, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
