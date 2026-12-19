# SPDX-License-Identifier: MIT
"""Compute signed series-boundary differences in an anonymized NSTEP2 TSV.

For a fresh, no-hit T series with all four event/rollover groups. Counts exclude
the first 256 attempts. The output describes group means, without extrapolating
to unprofiled runs or making a claim about hardware admission.
"""
import argparse
import csv
import json
import math
from pathlib import Path

HEADER = "events rollover count gap_count mean_gap_us plane stage mean_us".split()
HOST = "wait claim_reserve prepare admission callback postcheck finish".split()
ISSUE = "read_frame enqueue_panel enqueue_scan copy_index sync_index".split()
STREAM = "upload_noise fullk scan read_index winner".split()
KEYS = ((0, 0), (0, 1), (1, 0), (1, 1))


def require(ok, label):
    if not ok:
        raise ValueError(label)


def duration(token):
    value = float(token)
    require(math.isfinite(value) and value >= 0, "invalid duration")
    return value


def summarize(lines):
    reader = csv.reader(lines, delimiter="\t", strict=True)
    require(next(reader, None) == HEADER, "unexpected NSTEP2 TSV header")
    counts, records = {}, {key: {} for key in KEYS}
    for events, rollover, count, gaps, gap, plane, stage, value in reader:
        require(events in ("0", "1") and rollover in ("0", "1"), "invalid group")
        key = int(events), int(rollover)
        require(count.isdecimal() and gaps.isdecimal(), "invalid counters")
        meta = int(count), int(gaps), None if gap == "None" else duration(gap)
        require(counts.setdefault(key, meta) == meta, "inconsistent group counters")
        require((plane, stage) not in records[key], "duplicate stage")
        records[key][plane, stage] = duration(value)

    require(set(counts) == set(KEYS), "all four NSTEP2 groups required")
    n = sum(c for c, _, _ in counts.values())
    require(n > 0, "empty profile")
    # Attempt zero in the measured window has both flags. The last has no gap.
    sampled = (n - 1) // 61 + 1
    boundaries = (n - 1) // 64 + 1
    both = (n - 1) // (61 * 64) + 1
    expected = (n - sampled - boundaries + both, boundaries - both, sampled - both, both)
    last = ((n - 1) % 61 == 0, (n - 1) % 64 == 0)
    groups, values = [], {}
    for key, size in zip(KEYS, expected):
        events, rollover = key
        count, gaps, gap = counts[key]
        require(count == size and size > 0, "wrong sample or series frequency")
        require(gaps == count - int(key == last) and (gap is None) == (gaps == 0),
                "incorrect gap count or missing duration")
        data = records[key]
        required = {("host", k) for k in HOST} | {("issue", k) for k in ISSUE}
        if events:
            required.update(("stream", k) for k in STREAM)
        require(set(data) == required, "unexpected or missing stage")
        if events:
            require(data["stream", "fullk"] > 0 and data["stream", "winner"] == 0,
                    "invalid no-hit CUDA sample")
        # Only the seven consecutive host spans partition the timed attempt.
        # The frame read is inside admission. Other calls sit inside callback.
        host = {k: data["host", k] for k in HOST}
        frame = data["issue", "read_frame"]
        calls = math.fsum(data["issue", k] for k in ISSUE[1:])
        require(frame <= host["admission"] and 0 < calls <= host["callback"] + 1e-9,
                "nested timing exceeds its parent")
        row = dict(host, host_total=math.fsum(host.values()), read_frame=frame)
        values[key] = row
        groups.append(dict(events=events, rollover=rollover, count=count,
                           gap_count=gaps, mean_us=row))

    fields = HOST + ["host_total", "read_frame"]
    mean = {k: math.fsum(values[g][k] * counts[g][0] for g in KEYS) / n for k in fields}
    strata = []
    for events in (0, 1):
        extra = {k: values[events, 1][k] - values[events, 0][k] for k in fields}
        weighted = {k: v * counts[events, 1][0] / n for k, v in extra.items()}
        strata.append(dict(events=events, delta_us=extra, contribution_us_per_attempt=weighted))
    total = {k: math.fsum(s["contribution_us_per_attempt"][k] for s in strata) for k in fields}
    return dict(measured=n, event_samples=sampled, rollovers=boundaries, groups=groups,
                mean_us=mean, by_events=strata, contribution_us_per_attempt=total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tsv", type=Path)
    args = parser.parse_args()
    try:
        with args.tsv.open(encoding="utf-8", newline="") as stream:
            print(json.dumps(summarize(stream), indent=2, allow_nan=False))
    except (OSError, ValueError, csv.Error, OverflowError) as exc:
        parser.error(str(exc))
