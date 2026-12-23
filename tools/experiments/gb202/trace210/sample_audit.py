# SPDX-License-Identifier: MIT
"""Offline TRACE210 diagnostics. Poll proportions must not be used as time fractions."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from partial_gateway import partial_gateway
from trace_intervals import _merge, _minus

NS = 1_000_000_000
HOUR = 3600 * NS
DAY = 24 * HOUR
TRACE = "e1ccca238cf0af9f83963a8a58072849f2dc0722a7e3abf74b669ded67917ddb"
SAMPLES = "4402585c2805d893e6a6dfbab484bccec8682f88dead0767ad2ab3b001c40fb7"


def _read(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("unexpected data revision")
    return json.loads(raw)


def _contains(ranges, start, end):
    return any(lo <= start and end <= hi for lo, hi in ranges)


def _zero(r):
    return all(x == 0 for x in r[4:9])


def _bucket(hour):
    if 9 <= hour < 18:
        return "office"
    return "night" if hour < 6 or hour >= 22 else "shoulder"


def _point(stats, row):
    stats["sampled"] += 1
    stats["positive"] += int(any(row[i] > 0 for i in (4, 5, 7, 8)))
    stats["active_multiple"] += int(row[4] > 1)
    stats["unknown"] += int(row[6] > 0)
    stats["all_zero"] += int(_zero(row))


def audit(data, samples):
    days = data["working_days"]
    if not days or any(b - a != DAY or a % DAY for a, b in days):
        raise ValueError("expected complete local days from midnight")
    if any(a[1] > b[0] for a, b in zip(days, days[1:])):
        raise ValueError("unordered or overlapping days")
    spans = data["poll_series_spans"]
    # unknown covers the whole exact delivery profile. The second sample view
    # only removes known operational exclusions, with no claim of full capture.
    cuts = _merge([*data["additional_uncertain_intervals"],
                   *(r for key in ("test", "maintenance", "outage")
                     for r in data["exclusions"][key])])
    retained = _minus(days, cuts)
    totals, filtered = Counter(), Counter()
    groups = {name: Counter() for name in ("office", "shoulder", "night")}
    daily = []
    previous_time = None
    for r in samples:
        if len(r) != 17 or type(r[0]) is not int or (previous_time is not None and r[0] <= previous_time):
            raise ValueError("malformed or out-of-order poll")
        previous_time = r[0]
    for start, end in days:
        stats = Counter()
        previous = None
        for row in samples:
            t, ms = row[:2]
            if not start <= t < end:
                continue
            stats["polls"] += 1
            if row[16] != 0 or type(ms) is not int or not 0 <= ms <= 10000 or not _contains(spans, t, t):
                previous = None
                continue
            if any(type(x) is not int or x < 0 for x in row[4:12]):
                raise ValueError("invalid counters")
            _point(stats, row)
            if _contains(retained, t, t + (ms + 1) * 1_000_000):
                _point(filtered, row)
                _point(groups[_bucket((t - start) // HOUR)], row)
            if (previous is not None and t - previous[0] <= data["poll_max_link_ns"]
                    and _contains(spans, previous[0], t) and _zero(previous) and _zero(row)):
                stats["zero_pairs"] += 1
                if any(row[i] > previous[i] for i in (9, 10, 11)):
                    stats["hidden_growth"] += 1
                    stats["growth_mask_zero"] += int(row[15] == 0)
            previous = row
        totals.update(stats)
        daily.append(dict(stats))
    return dict(polls=dict(totals), by_day=daily, after_known_exclusions=dict(filtered),
                sampled_hours={k: dict(v) for k, v in groups.items()})


def summarize(root):
    data = _read(root / "trace.json", TRACE)
    samples = _read(root / "samples.json", SAMPLES)
    result = audit(data, samples)
    for ours, recorded in zip(result["by_day"], data["daily"], strict=True):
        if any(ours[a] != recorded[b] for a, b in
               (("polls", "polls"), ("sampled", "complete_polls"), ("positive", "busy_polls"),
                ("unknown", "unknown_nonzero_polls"))):
            raise ValueError("poll reconstruction disagrees with archive")
    result["paired_requests"] = len(data["requests"])
    result["coverage_ns"] = sum(b-a for a, b in _merge(data["coverage"]))
    result["gateway"] = partial_gateway(data["partial_gateway_and_freeze"])
    return result


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), indent=2))
