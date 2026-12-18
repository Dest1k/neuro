"""Intersect proof stages and synthetic HOLD windows in the pinned PROFILE1 archive.

Run next to board.py and first_hit.py. Only grouped and relative timings leave
this process. Intervals describe open host calls, including any scheduling gaps.
"""

import argparse
import json
from itertools import pairwise
from pathlib import Path
from statistics import median

from board import SHA256, archive, embedded, require, samples
from first_hit import classify

DIGEST = "4a0dd9755424fe2d6fa13287454e0f4ec049f6132d6df031877875ec190b1eb7"
STAGES = {"build": (1, 2), "verify": (2, 3), "both": (1, 3)}
LABELS = ("to_proof", "proof", "verify", "to_ledger", "ledger", "finish")
LIMIT_NS = 5_000_000


def hist(left, right, intervals):
    """Integer ns at concurrency 0..4, including gaps. Each worker has disjoint intervals."""
    require(left <= right)
    edges = {}
    for a, b in intervals:
        require(a <= b)
        if b <= left or a >= right:
            continue
        a, b = max(a, left), min(b, right)
        if a < b:
            edges[a] = edges.get(a, 0) + 1
            edges[b] = edges.get(b, 0) - 1
    spans = [0] * 5
    count, t = 0, left
    for nxt, change in sorted(edges.items()):
        spans[count] += nxt - t
        count += change
        require(0 <= count <= 4)
        t = nxt
    spans[count] += right - t
    require(count == 0 and sum(spans) == right - left)
    return spans


def at(t, intervals):
    return sum(a <= t < b for a, b in intervals)


def span(h, stage):
    a, b = STAGES[stage]
    return h[a], h[b]


def cut(a, b, c, d):
    return max(0, min(b, d) - max(a, c))


def q(ns, p):
    return sorted(ns)[(len(ns) * p + 99) // 100 - 1]


def pct(x, y):
    return round(100 * x / y, 6) if y else None


def load(root):
    require(SHA256["profile1-proof"] == DIGEST)
    data = archive(root, "profile1-proof")
    # Check the matching NDRAIN1 and NRESUME1 records for each worker.
    official = classify(data)
    require(data["tags"]["mapping"]["clock"] == "CLOCK_MONOTONIC")
    for job in ("res", "verify"):
        require(data["jobs"][job]["meta"]["rc"] == 0)
    check = data["jobs"]["verify"]["r"]
    require(
        check["proof_ok"]
        and check["verified"] == check["unique_roots"] == 413
        and not check["duplicate_roots"]
        and not check["qualified"]
    )
    result = json.loads(embedded(data, "result.json"))
    workers = json.loads(embedded(data, "workers.json"))
    tags = data["tags"]["workers"]
    require(tags["sha"] == data["files"]["workers.json"]["sha"])
    require(
        result["drain_events"]
        and result["attempt_timing"]
        and result["synthetic_arrivals"]
    )
    start, end = [data["jobs"]["res"]["meta"][k][1] for k in ("start", "end")]
    require(end - start == 18_793_376_934)
    ids = set()
    hits = {}
    for i in range(4):
        k = str(i)
        pid = result["workers"][k]["pid"]
        require(
            pid == workers[k]["pid"] == tags["workers"][k]["pid"] and pid not in ids
        )
        ids.add(pid)
        _, rows = samples(data, result, i, True)
        require(len(rows) == [104, 104, 102, 103][i])
        for h in rows:
            require(
                all(type(x) is int for x in h)
                and start <= h[0] <= h[1] < h[2] < h[3] <= h[6] <= end
            )
            require((i, h[0]) not in hits)
            hits[i, h[0]] = tuple(h)
    require(
        len(hits) == 413
        and len(official["slow_stops"]) == 6
        and official["first_attempts"] == 36
        and len(official["first_hits"]) == 1
    )
    return result, official, hits


def describe(rows):
    durations = [t for t, _, _ in rows]
    total = sum(durations)
    shared = sum(x for _, _, x in rows)
    return {
        "n": len(rows),
        "total_ns": total,
        "shared_ns": shared,
        "shared_pct": pct(shared, total),
        "min_ns": min(durations, default=None),
        "max_ns": max(durations, default=None),
        "p50_ns": median(durations) if rows else None,
        "p95_ns": q(durations, 95) if rows else None,
        "gt5ms": sum(t > LIMIT_NS for t in durations),
    }


def stages(hits, neighbors, stage):
    rows = []
    for (i, _), hit in hits.items():
        a, b = span(hit, stage)
        counts = hist(a, b, neighbors[i])
        require(not counts[4])
        rows.append((b - a, at(a, neighbors[i]), b - a - counts[0]))
    alone = [r for r in rows if not r[2]]
    joined = [r for r in rows if not r[1] and r[2]]
    by_start = [describe([r for r in rows if r[1] == n]) for n in range(4)]
    require(len(alone) + len(joined) == by_start[0]["n"])
    return {
        "all": describe(rows),
        "by_start": by_start,
        "alone": describe(alone),
        "joined_later": describe(joined),
    }


def timeline(windows):
    counts = hist(min(a for a, _ in windows), max(b for _, b in windows), windows)
    union = sum(counts[1:])
    worker = sum(n * t for n, t in enumerate(counts))
    require(worker == sum(b - a for a, b in windows))
    return {
        "n": len(windows),
        "active_ns": counts,
        "union_ns": union,
        "worker_ns": worker,
        "four_pct_union": pct(counts[4], union),
        "shared_worker_pct": pct(worker - counts[1], worker),
    }


def clipped(hit, entry, seen, neighbors):
    # Clip only the worker's own stages. Count the union of all foreign stages
    # once, even if several workers intersect the same nanosecond.
    row = {}
    for stage in STAGES:
        a, b = span(hit, stage)
        row[stage + "_start_others"] = at(a, neighbors)
        duration = cut(a, b, entry, seen)
        alone = hist(max(entry, a), min(b, seen), neighbors)[0] if duration else 0
        row[stage + "_ns"] = duration
        row[stage + "_shared_ns"] = duration - alone
    for suffix in ("_ns", "_shared_ns"):
        require(row["both" + suffix] == row["build" + suffix] + row["verify" + suffix])
    return row


def analyze(root):
    result, official, hits = load(root)
    neighbors = {
        i: [span(h, "both") for (j, _), h in hits.items() if i != j] for i in range(4)
    }
    first = {min(key for key in hits if key[0] == i) for i in range(4)}
    windows = [span(h, "both") for h in hits.values()]
    later = [span(h, "both") for key, h in hits.items() if key not in first]
    stage_stats = {name: stages(hits, neighbors, name) for name in STAGES}
    pooled = timeline(windows)
    require(stage_stats["both"]["all"]["shared_pct"] == pooled["shared_worker_pct"])
    cycles, slow = [], []
    matched = intersecting = observations = 0
    for phase in result["phases"]:
        if "drain_ns" not in phase:
            continue
        epoch = phase["epoch"]
        entry = phase["request_in_ns"]
        frame = result["frames"][phase["frame"]]
        ordered = sorted(phase["workers"].items(), key=lambda item: -item[1]["ack_ns"])
        require(len(ordered) == 4)
        last_seen = max(w["seen_ns"] for _, w in ordered)
        occupancy = hist(entry, last_seen, windows)
        maximum = ordered[0][1]["ack_ns"] - entry
        require(phase["drain_ns"] == maximum == phase["first_ns"] - entry)
        num_slow = 0
        for rank, (key, w) in enumerate(ordered, 1):
            observations += 1
            i = int(key)
            before, after = frame["writes"][key]
            done, seen, ack = (w[k] for k in ("done_ns", "seen_ns", "ack_ns"))
            require(entry <= frame["start_ns"] <= before <= after <= frame["end_ns"])
            require(
                before <= seen <= ack
                and done <= seen
                and w["sequence"] == frame["sequences"][key]
            )
            hit = hits.get((i, done))
            if hit is None:
                require(ack - entry <= LIMIT_NS)
                continue
            matched += 1
            original = w["hit"]
            require(original["done_ns"] == done and original["hold_seen_ns"] == seen)
            require(
                original["window_start_ns"] == max(entry, done)
                and original["window_ns"] == seen - max(entry, done)
            )
            overlap = [cut(entry, seen, a, b) for a, b in pairwise(hit)]
            require(dict(zip(LABELS, overlap)) == original["overlap_ns"])
            require(
                {k: b - a for k, a, b in zip(LABELS, hit, hit[1:])}
                == original["stage_ns"]
            )
            intersecting += overlap[1] + overlap[2] > 0
            if ack - entry <= LIMIT_NS:
                continue
            num_slow += 1
            require(done < entry and hit[3] <= seen and hit[2] > entry)
            (ref,) = [
                s
                for s in official["slow_stops"]
                if s["epoch"] == epoch and s["gpu"] == i
            ]
            require(
                not ref["first_after_grant"]
                and ref["ack_ms"] == round((ack - entry) / 1e6, 6)
            )
            row = clipped(hit, entry, seen, neighbors[i])
            require(row["both_ns"] == overlap[1] + overlap[2])
            row.update(
                cycle=epoch,
                ack_rank=rank,
                entry_ack_ns=ack - entry,
                entry_seen_ns=seen - entry,
                seen_ack_ns=ack - seen,
                entry_seen_shared_ns=seen - entry - hist(entry, seen, neighbors[i])[0],
            )
            slow.append(row)
        cycles.append(
            {
                "cycle": epoch,
                "slow": num_slow,
                "active_at_entry": at(entry, windows),
                "peak_through_last_seen": max(n for n, v in enumerate(occupancy) if v),
                "max_entry_seen_ns": last_seen - entry,
                "max_entry_ack_ns": maximum,
            }
        )
    require(
        observations == official["stop_observations"]
        and matched == official["stopped_on_hit"]
    )
    require(len(cycles) == 8 and len(slow) == len(official["slow_stops"]))
    totals = {k: sum(r[k] for r in slow) for k in slow[0] if k.endswith("_ns")}
    return {
        "archive_sha256": DIGEST,
        "observations": observations,
        "matched": matched,
        "intersecting": intersecting,
        "timeline": pooled,
        "excluding_first_hit_per_worker": timeline(later),
        "stages": stage_stats,
        "cycles": cycles,
        "slow": slow,
        "slow_totals": totals,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_directory", type=Path)
    print(
        json.dumps(
            analyze(parser.parse_args().archive_directory), indent=2, allow_nan=False
        )
    )
