#!/usr/bin/env python3
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MAC = 32212254720


def rows(name):
    with (ROOT / "docs" / name).open(newline="") as source:
        return list(csv.DictReader(source))


def steady(name, mode):
    matches = [row for row in rows(name) if row["interval"] == "steady" and row["mode"] == mode]
    assert len(matches) == 1
    row = matches[0]
    attempts = int(row["attempts"])
    seconds = float(row["seconds"])
    measured = float(row["us_per_attempt"])
    assert abs(seconds * 1e6 / attempts - measured) < 0.001
    expected_rate = attempts * MAC / seconds / 1e12
    assert abs(expected_rate - float(row["th_s"])) < 0.000001
    return measured


def rollover_costs():
    """Weight within-group differences using LIVECT10's published T aggregates."""
    path = ROOT / "docs" / "gb202-livect10-nstep2-20261219.tsv"
    groups = {}
    counts = {}
    stages = ("claim_reserve", "prepare")
    with path.open(newline="") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            if row["plane"] != "host" or row["stage"] not in stages:
                continue
            group = int(row["events"]), int(row["rollover"])
            n = int(row["count"])
            assert counts.setdefault(group, n) == n
            key = group, row["stage"]
            assert key not in groups
            groups[key] = float(row["mean_us"])
    assert counts == {(0, 0): 22419, (0, 1): 356, (1, 0): 374, (1, 1): 6}
    return tuple(
        sum(
            counts[e, 1] * (groups[(e, 1), stage] - groups[(e, 0), stage])
            for e in (0, 1)
        ) / sum(counts.values())
        for stage in stages
    )


def main():
    b = steady("gb202-livebc9-20261219.csv", "B")
    c = steady("gb202-livebc9-20261219.csv", "C")
    ct_c = steady("gb202-livect10-20261219.csv", "C")
    ct_t = steady("gb202-livect10-20261219.csv", "T")
    gap = c - b

    reserve, prepare = rollover_costs()
    rollover = reserve + prepare
    # Published offline CPU deltas from PREPSERIES11, CLAIMCPU10 and ROLLCOST14.
    local_prep_delta = 4.383
    local_claim = 21.040
    forced_poll = 14.466

    paired = defaultdict(dict)
    for row in rows("gb202-rollcost14-20261219.csv"):
        if row["scenario"] == "hold":
            paired[int(row["sample"])][row["variant"]] = row
    assert len(paired) == 12
    cancelled, retained = [], []
    for pair in paired.values():
        cached = pair["cached"]
        refresh = pair["refresh"]
        delta = int(refresh["grant_to_compute_ns"]) - int(cached["grant_to_compute_ns"])
        (cancelled if int(cached["cancelled"]) else retained).append(delta)
    assert len(cancelled) == 7 and len(retained) == 5
    cancellation_delta = statistics.fmean(cancelled) / 1000
    retained_delta = statistics.fmean(retained) / 1000
    assert abs(cancellation_delta + 1016.088) < 0.001
    assert abs(retained_delta - 25.800) < 0.001
    per_series = -cancellation_delta
    observed_q = len(cancelled) / len(paired)

    result = {
        "livebc9": {
            "b_us": b,
            "c_us": c,
            "gap_us": gap,
            "time_c_over_b": c / b,
            "rate_c_over_b": b / c,
            "gap_if_rollover_removed_us": gap - rollover,
            "rollover_fraction_of_gap_if_applied": rollover / gap,
        },
        "livect10": {
            "c_us": ct_c,
            "t_us": ct_t,
            "t_minus_c_us": ct_t - ct_c,
            "time_t_over_c": ct_t / ct_c,
            "rate_t_over_c": ct_c / ct_t,
            "ct_c_minus_bc_c_us": ct_c - c,
        },
        "rollover_inputs": {
            "reserve_us": reserve,
            "prepare_us": prepare,
            "total_us": rollover,
            "local_prep_delta_share_of_prepare": local_prep_delta / prepare,
            "local_prep_delta_share_of_rollover": local_prep_delta / rollover,
            "local_claim_us": local_claim,
            "note": "CPU values are not server measurements and are not substituted for T.",
        },
        "control": {
            "forced_poll_amortized_us": forced_poll / 64,
            "forced_poll_fraction_of_gap": (forced_poll / 64) / gap,
            "cancelled_subgroup_delta_us": cancellation_delta,
            "retained_subgroup_delta_us": retained_delta,
            "sensitivity_per_cancelled_series_us": per_series / 64,
            "sensitivity_at_observed_q_us": per_series / 64 * observed_q,
            "observed_q": observed_q,
            "note": "Outcome subgroups are not independent causal estimates and are not added to NSTEP2 costs.",
        },
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
