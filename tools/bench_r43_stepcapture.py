"""Local paired cost by stage, AB then BA. Serialization happens after all timings."""

import argparse
import gc
import json
import platform
import sys
from pathlib import Path
from statistics import median, quantiles
from time import monotonic_ns, perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_r43_stepcapture as c

BLOCK = 256
WARM = 6
PAIRS = 48


def trial(stage, cut, observed):
    engine = stage == "engine"
    opts = {"length": 4} if cut else {}
    if engine:
        prepared = [c.scheduler_inputs(**opts) for _ in range(BLOCK)]
    else:
        (s, plan, runner), _ = c.scheduler_inputs(**opts)
        source = s.update_from_output(plan, runner)[0].outputs[0]
        prepared = [
            c.processor_inputs(source, observed, keep=2 if cut else None) for _ in range(BLOCK)
        ]
    calls = [(i, *args) for i, (args, _) in enumerate(prepared, 1)]
    outputs, log = [], []
    # Identical lifetime for return values. Logging includes the clock, scalar
    # copies and list growth. Fresh inputs, cleanup and assertions stay outside.
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        if engine and observed:
            start = perf_counter_ns()
            for i, s, plan, runner in calls:
                outputs.append(c.engine(log, i, s, plan, runner))
        elif engine:
            start = perf_counter_ns()
            for i, s, plan, runner in calls:
                outputs.append(s.update_from_output(plan, runner))
        elif observed:
            start = perf_counter_ns()
            for i, p, batch in calls:
                outputs.append(c.processor(log, i, p, batch))
        else:
            start = perf_counter_ns()
            for i, p, batch in calls:
                outputs.append(p.process_outputs(batch))
        elapsed = perf_counter_ns() - start
    finally:
        if was_enabled:
            gc.enable()
    assert len(outputs) == BLOCK and len(log) == (BLOCK if observed else 0)
    assert all(
        row.step == i and row.event == "group" and row.ns is not None
        for i, row in enumerate(log, 1)
    )
    if engine:
        assert all(len(o[0].outputs[0].new_token_ids) == (4 if cut else 6) for o in outputs)
    else:
        assert all(
            len(effects[1]) == 1 and len(effects[1][0].ids) == (2 if cut else 6)
            for _, effects in prepared
        )
    return elapsed


def clock_trial(read):
    values = []
    if read:
        start = perf_counter_ns()
        for i in range(BLOCK):
            values.append(monotonic_ns())
    else:
        start = perf_counter_ns()
        for i in range(BLOCK):
            values.append(i)  # noqa: PERF402 - match the timed clock loop
    return perf_counter_ns() - start


def pairs(run):
    rows = []
    for i in range(-WARM, PAIRS):
        order = "AB" if i % 2 == 0 else "BA"
        row = {arm: run(arm == "B") for arm in order}
        if i >= 0:
            rows.append([order, row["A"], row["B"]])
    return rows


def measure():
    records = {}
    for stage in ("engine", "processor"):
        for cut in (False, True):
            name = stage + ("_two_cuts" if cut else "_full")
            records[name] = pairs(
                lambda observed, stage=stage, cut=cut: trial(stage, cut, observed)
            )
    # A separate control. Never subtract it from real paired observations.
    records["clock_read"] = pairs(clock_trial)
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "block": BLOCK,
        "warm_pairs": WARM,
        "measured_pairs": PAIRS,
        "columns": ["order", "plain_block_ns", "observed_block_ns"],
        "profiles": records,
    }


def summary(data):
    n = data["block"]

    def summarise(rows):
        diffs = [(b - a) / n for _, a, b in rows]
        lo, *_, hi = quantiles(diffs, n=10, method="inclusive")
        return {
            "plain_median_ns": round(median(a / n for _, a, b in rows), 1),
            "observed_median_ns": round(median(b / n for _, a, b in rows), 1),
            "paired_median_ns": round(median(diffs), 1),
            "paired_p10_ns": round(lo, 1),
            "paired_p90_ns": round(hi, 1),
            "negative_pairs": sum(d < 0 for d in diffs),
            "paired_AB_ns": round(median((b - a) / n for order, a, b in rows if order == "AB"), 1),
            "paired_BA_ns": round(median((b - a) / n for order, a, b in rows if order == "BA"), 1),
        }

    return {name: summarise(rows) for name, rows in data["profiles"].items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--measure", type=Path, metavar="SOURCE_ROOT", help="pinned local r43 tree")
    mode.add_argument("--summary", action="store_true", help="summarize paired blocks on stdin")
    args = parser.parse_args()
    if args.measure:
        c.load_snapshot(args.measure)
        result = measure()
    else:
        result = summary(json.load(sys.stdin))
    print(json.dumps(result, sort_keys=True, indent=2))
