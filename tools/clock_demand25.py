"""Offline summaries of sampled demand. This tool cannot authorize a handoff."""

import json
import math
import statistics
import sys
from datetime import datetime

PAIR = ("vllm:num_requests_running", "vllm:num_requests_waiting")
COUNTERS = (
    "vllm:prompt_tokens_total",
    "vllm:generation_tokens_total",
    "vllm:e2e_request_latency_seconds_count",
)
REASONS = ("stop", "length", "repetition", "abort", "error")
ENGINE = '{engine="0"}'
FINISHED = tuple(
    'vllm:request_success_total{engine="0",finished_reason="' + r + '"}'
    for r in REASONS
)


def count(n):
    if type(n) is not int or n < 0:
        raise ValueError("bad count")
    return n


def number(v):
    if type(v) not in (str, int, float):
        raise ValueError("bad series")
    n = float(v)
    if not math.isfinite(n) or n < 0 or not n.is_integer():
        raise ValueError("bad series")
    return int(n)


def decode(row):
    m, v = row["m"], row["v"]
    duration = row["duration"]
    if (
        row["bad"] is not False
        or type(duration) not in (float, int)
        or not 0 <= duration < 10
        or set(v)
        != {k + ENGINE for k in PAIR + COUNTERS}
        | set(FINISHED)
        | {"process_start_time_seconds"}
    ):
        raise ValueError("missing or ambiguous")
    start = float(v["process_start_time_seconds"])
    if not math.isfinite(start) or start <= 0:
        raise ValueError("engine")
    epoch = count(m["idle_epoch"])
    identity = (start, count(m["runtime_generation"]), count(m["miner_generation"]))
    gate = sum(count(m[k + "_count"]) for k in ("active", "queued", "unknown")) == 0
    engine = sum(number(v[k + ENGINE]) for k in PAIR) == 0
    stock = (
        m["miner_paused"] is False
        and m["miner_running"] is True
        and m["srb_state"] == "running"
        and m["gpu_unknown"] is False
        and m["stop_failed"] is False
    )
    counters = tuple(number(v[k + ENGINE]) for k in COUNTERS) + tuple(
        number(v[k]) for k in FINISHED
    )
    return (
        gate,
        engine,
        stock,
        (identity, epoch, counters),
        m["idle_remaining"] is not None,
    )


def distribution(spans):
    result = {"runs": len(spans), "single": spans.count(0)}
    if spans:
        result.update(
            median=round(statistics.median(spans), 3), max=round(max(spans), 3)
        )
    result["at_least_s"] = {
        str(t): sum(x >= t for x in spans) for t in (10, 30, 60, 120, 300)
    }
    return result


def summarize(rows):
    runs = [[], []]
    clean = engine_idle = both = eligible = timer = omissions = splits = 0
    previous = last_end = key = prior = None
    transitions = missed = changes = 0
    n = 0
    for row in rows:
        n += 1
        stamp = datetime.fromisoformat(row["ts"])
        if stamp.tzinfo is None:
            raise ValueError("timezone required")
        t = stamp.timestamp()
        adjacent = previous is not None and 9 <= t - previous <= 11
        if previous is not None and t <= previous:
            raise ValueError("order")
        previous = t
        try:
            gate, engine, stock, current, armed = decode(row)
            omissions += bool(count(row["omitted"]))
        except (ValueError, TypeError, KeyError, OverflowError):
            last_end = prior = None
            continue
        clean += 1
        engine_idle += engine
        both += gate and engine
        timer += armed
        zero = gate and engine and stock
        if prior and adjacent and prior[0] < t and prior[1] == current[0]:
            changed = prior[2] != current[1]
            changes += changed
            if zero and not prior[3]:
                transitions += 1
                missed += not changed
        prior = t + row["duration"], current[0], current[1], zero
        if not zero:
            last_end = None
            continue
        eligible += 1
        joining = last_end is not None and adjacent and last_end < t
        if joining and current != key:
            splits += 1
        for strict, seq in enumerate(runs):
            if not joining or (strict and current != key):
                seq.append([t + row["duration"], t])
            else:
                seq[-1][1] = t
        last_end = t + row["duration"]
        key = current
    return dict(
        rows=n,
        usable=clean,
        omission_rows=omissions,
        engine_idle=engine_idle,
        both=both,
        stock_and_both=eligible,
        timer_seen=timer,
        changed_edges=splits,
        to_zero=transitions,
        unchanged_to_zero=missed,
        epoch_changes=changes,
        **{
            name: distribution([max(0, b - a) for a, b in seq])
            for name, seq in zip(("sampled", "stable"), runs)
        },
    )


if __name__ == "__main__":
    print(json.dumps(summarize(map(json.loads, sys.stdin)), indent=2))
