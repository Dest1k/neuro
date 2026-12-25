"""Offline regression for one redacted, failed cold calibration. No grant API."""
from copy import deepcopy
from pathlib import Path
import json

LIMITS = dict(pulse=5_000_000, revoke_to_ack=5_000_000, reset_to_release=300_000_000)


def expect(ok):
    if not ok:
        raise ValueError("unexpected cold regression")


def matches(actual, expected):
    # Reject integer substitutes for booleans and unexpected fields.
    expect(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True))


def check(doc):
    expect(set(doc) == set("kind limits_ns at_ns phase_ns summary_ns receipt_elapsed_boottime_ns decision ranks".split()))
    expect(doc["kind"] == "cold_diagnostic")
    matches(doc["limits_ns"], LIMITS)
    matches(doc["decision"], dict(credit_requested=True, cold_ok=False, failure="completion_after_cutoff",
        accepted_result=False, credited=False, control_present=False, main_present=False,
        trial_present=False, cuda_kernel_overlap_ns=None))
    matches(doc["receipt_elapsed_boottime_ns"], 4_278_836_903)
    clock = doc["at_ns"]
    matches(clock, dict(begin=0, started=1_492_098_021, revoke=3_622_094_239, until=3_623_032_840,
                        stop=3_754_403_686, recorded=4_278_504_976, deadline=40_000_000_000))
    started, revoke, until, stop, end = (clock[k] for k in ("started", "revoke", "until", "stop", "recorded"))
    rows = doc["ranks"]
    expect(type(rows) is list and len(rows) == 4)
    for i, row in enumerate(rows):
        events = row["at_ns"]
        keys = "grant grant_end admit submit hold hold_end done seen ack reset release".split()
        expect(set(events) == set(keys) and all(type(t) is int for t in events.values()))
        g, ge, a, s, h, he, d, seen, ack, reset, release = (events[k] for k in keys)
        expect(started < g <= ge <= a <= s <= revoke <= h <= he <= until < d <= seen <= ack <= stop <= reset <= release <= end)
        expect(0 < until-g <= LIMITS["pulse"])
        checks = dict(completion_in_time=d <= until, hold_in_time=he <= until,
                      ack_in_time=0 <= ack-revoke <= LIMITS["revoke_to_ack"],
                      barrier_in_time=0 <= release-reset <= LIMITS["reset_to_release"])
        expect(checks == dict(completion_in_time=False, hold_in_time=True, ack_in_time=False, barrier_in_time=True))
        spans = dict(grant_to_admit=a-g, submit_budget=until-s, submit_to_done=d-s, done_late=d-until,
                     hold_margin=until-he, revoke_to_ack=ack-revoke, done_to_ack=ack-d,
                     stop_to_reset=reset-stop, reset_to_release=release-reset)
        matches(row, dict(rank=i, tiles=61_440, grants=1, prepared=True, grant_recorded=True,
                          closing_recorded=True, resume=True, drained=True, barrier=True,
                          within_limit=False, at_ns=events, duration_ns=spans, checks=checks))
    first = min(r["at_ns"]["grant"] for r in rows)
    sent = max(r["at_ns"]["grant_end"] for r in rows)
    ack = max(r["at_ns"]["ack"] for r in rows)
    release = max(r["at_ns"]["release"] for r in rows)
    matches(doc["phase_ns"], dict(begin_to_started=started, started_to_first_grant=first-started,
            first_grant_to_last_ack=ack-first, last_ack_to_stop=stop-ack,
            stop_to_last_release=release-stop, last_release_to_recorded=end-release))
    matches(doc["summary_ns"], dict(grant_fanout=sent-first, revoke_to_last_ack=ack-revoke,
                                    whole=sum(doc["phase_ns"].values())))
    expect(doc["summary_ns"]["whole"] == end)


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_name("l652.json").read_bytes())
    check(data)
    for path, replacement in [
        (("decision", "credited"), True), (("decision", "cuda_kernel_overlap_ns"), 0),
        (("ranks", 0, "grants"), 2), (("ranks", 1, "tiles"), 0),
        (("ranks", 2, "barrier"), False), (("ranks", 3, "within_limit"), True),
        (("ranks", 0, "at_ns", "ack"), 1), (("limits_ns", "revoke_to_ack"), 150_000_000),
        (("ranks", 2, "duration_ns", "submit_to_done"), 42),
    ]:
        changed = deepcopy(data)
        cur = changed
        for key in path[:-1]:
            cur = cur[key]
        cur[path[-1]] = replacement
        try:
            check(changed)
        except ValueError:
            continue
        raise RuntimeError("mutation accepted")
    print("4 ranks verified, 9 mutations rejected, no credit")
