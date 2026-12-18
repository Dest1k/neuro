"""Audit one constant-difficulty SRB idle interval from a private numeric export.

No gateway, miner, credentials or original pool log are needed. Output contains
aggregates only. A log ACK is evidence from the client, not pool-side accounting.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def uint(value):
    return type(value) is int and value >= 0


def summarize(data):
    rows, marks, log = data["rows"], data["marks"], data["log"]
    require(data["error"] is None and not log["warnings"], "incomplete interval")
    require(len(rows) == len(marks) >= 2, "missing scans or log positions")
    diff = log["single"]
    require(uint(diff) and diff > 0 and log["diff"] == [diff], "ambiguous difficulty")
    times = []  # doubled midpoints in nanoseconds
    for i, ((start, stop, frozen, boards), (stamp, inode, offset)) in enumerate(zip(rows, marks)):
        require(all(map(uint, (start, stop, stamp, inode, offset))) and start <= stop <= stamp,
                "invalid scan or log timestamp")
        require(not i or (marks[i-1][0] < start and marks[i-1][1] == inode
                          and marks[i-1][2] <= offset), "discontinuous sampling or log rotation")
        require(frozen == 0 and len(boards) == 4, "paused or missing board")
        for sample in boards:
            require(len(sample) == 5 and all(uint(x) and x < 2**32-1 for x in sample),
                    "invalid board counters")
            free, temp, mw, util, thermal = sample
            require(util <= 100 and not thermal and temp < 92 and free >= 512 and mw > 0,
                    "invalid reading or cycle-1 stop condition")
        times.append(start + stop)
    gaps = [b - a for a, b in zip(times, times[1:])]
    require(max(gaps) <= 2_000_000_000, "NVML gap above one second")
    seconds = (marks[-1][0] - marks[0][0]) / 1e9
    require(math.isclose(seconds, log["span"], rel_tol=0, abs_tol=1e-9), "log duration")
    brackets = {(a[0], b[0]) for a, b in zip(marks, marks[1:]) if b[2] > a[2]}
    counts = [0] * 4
    rejected = stale = 0
    # Keep whole scan intervals inside the log window. Never project board
    # power beyond an observation or place a receipt at an invented time.
    first = next(i for i, t in enumerate(times) if t >= 2 * marks[0][0])
    require(first < len(times) - 1, "no common complete scan interval")
    aligned = 0
    for lo, hi, card, ok, late, _ in log["acks"]:
        require((lo, hi) in brackets and uint(card) and card < 4, "unbound ACK")
        require(ok in (0, 1) and late in (0, 1), "invalid ACK state")
        counts[card] += ok
        rejected += 1 - ok
        stale += late
        if ok and 2 * lo >= times[first] and 2 * hi <= times[-1]:
            aligned += 1
    for lo, hi, value in log["totals"]:
        require((lo, hi) in brackets and math.isfinite(value) and value >= 0, "invalid Total")
    duration = (times[-1] - times[0]) / 2e9
    common_s = (times[-1] - times[first]) / 2e9
    cards = []
    common_j = 0
    for i in range(4):
        samples = [row[3][i] for row in rows]
        # (sum of two mW samples) * (twice elapsed ns) / 4e12 gives joules.
        areas = [(a[2] + b[2]) * gap for a, b, gap in zip(samples, samples[1:], gaps)]
        joules = sum(areas) / 4e12
        common_j += sum(areas[first:]) / 4e12
        cards.append(dict(index=i, accepted=counts[i], min_free_mib=min(s[0] for s in samples),
                          peak_c=max(s[1] for s in samples), at_91_c=sum(s[1] == 91 for s in samples),
                          mean_w=joules/duration, wh=joules/3600))
    work = sum(counts) * diff
    # Do not publish a point estimate if an accepted ACK could straddle
    # a boundary of the common interval.
    return dict(log_seconds=seconds, difficulty=diff, accepted=sum(counts), rejected=rejected,
                stale_flags=stale, accepted_difficulty=work, difficulty_per_second=work/seconds,
                reported_total_th_s=[r[-1] for r in log["totals"]], samples=len(rows),
                nvml_seconds=duration, max_gap_ms=max(gaps)/2e6, cards=cards,
                board_wh=sum(c["wh"] for c in cards), board_mean_w=sum(c["mean_w"] for c in cards),
                common_seconds=common_s, common_board_j=common_j, fully_contained_accepted=aligned,
                difficulty_per_board_j=work/common_j if aligned == sum(counts) else None,
                independent_pool_accounting=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    result = summarize(json.loads(raw))
    result["snapshot_sha256"] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(result, indent=2, allow_nan=False))
