"""Verify the journal pairs, real NIF1/NDRAIN2 frames and both independent orderings."""

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))
from fleet_drain import _record_bytes
from run import CASES, CHECKS, MODES, digest, modes


def check(ok):
    if not ok:
        raise ValueError("invalid claim or control trace")


def ordered(*t):
    check(t[0] > 0 and tuple(sorted(t)) == t)


def verify(r, raw, mode, case):
    measured = case in (*CASES, "slow")
    check(measured or (mode == "on" and case in CHECKS))
    check(
        (r["schema"], r["variant"], r["scenario"])
        == ("neuro.claimwait39.v1", mode, case)
    )
    check(
        all(
            type(v) is int
            for k, v in r.items()
            if k not in ("schema", "scenario", "variant")
        )
    )
    check(
        r["foreign"] == int(mode == "on") and r["forced_calls"] == r["requested_calls"]
    )
    io = case in ("file", "dir", "file_ack", "dir_ack")
    fatal = io or case == "reclaim"
    hold = (measured and case != "continuous") or case.endswith("_ack")
    calls = 66 if case == "continuous" else 65 if measured or case == "swap" else 64
    check(
        r["calls"] == r["admit_calls"] == r["attempts"] == calls
        and r["tiles"] == calls * 61440
    )
    check(r["cancelled"] == 0 and r["jobs"] == 1 + int(case == "swap"))
    check(r["fatal"] == r["errors"] == int(fatal) and r["injected"] == int(io))
    check(r["acks"] == int(hold) and r["calls_at_ack"] == (64 if hold else -1))
    commands = {2: (0, 0, 1000)}
    snapshots = {1: 0}
    if hold:
        commands[3] = (r["hold_start"], 0, 0)
        snapshots[3] = 64 * 61440
        if measured:
            commands[4] = (r["grant4"], 0, 1000)
    events, actual = _record_bytes(
        raw,
        commands,
        generation="0123456789abcdef0123456789abcdef",
        shutdown_ns=r["file_entry"] if case == "eof" else None,
    )
    check(
        events.keys() == commands.keys()
        and actual == snapshots
        and len(raw.splitlines()) == len(commands) + 1 + int(case == "eof")
    )
    ordered(
        events[2][1],
        r["first"],
        events[2][0],
        r["compute64_end"],
        r["claim_begin"],
        r["file_entry"],
        r["file_start"],
        r["claim_end"],
    )
    if io:
        ordered(r["file_start"], r["failure"], r["claim_end"])
        check(not r["dir_return"])
        if case.startswith("dir"):
            ordered(r["file_start"], r["file_return"], r["dir_entry"], r["failure"])
        else:
            check(not r["dir_entry"] and not r["file_return"])
    else:
        ordered(
            r["file_start"],
            r["file_return"],
            r["dir_entry"],
            r["dir_return"],
            r["claim_end"],
        )
        check(not r["failure"])
    if hold:
        seen, admit, submit, done, ack = events[3]
        ordered(events[2][0], admit, submit, r["compute64_end"], done, r["claim_begin"])
        ordered(r["file_entry"], r["hold_start"], r["file_start"])
        ordered(
            r["hold_start"],
            r["read3"],
            seen,
            r["drop3"],
            ack,
            r["ack3"],
            r["received3"],
        )
        check(r["drops"] == 2)
        if io:
            ordered(r["received3"], r["file_start"], r["failure"])
        else:
            ordered(
                r["received3"],
                r["grant4"],
                r["read4"],
                events[4][1],
                r["final_admit"],
                r["compute65"],
                events[4][0],
            )
        if mode == "off":
            ordered(
                r["claim_end"], r["poll_begin"], r["read3"], r["ack3"], r["poll_end"]
            )
    else:
        check(not r["ack3"] and not r["received3"])
    if not measured:
        check(r["forced_calls"] == int(case == "eof"))
        if case == "swap":
            ordered(r["claim_end"], r["final_admit"], r["compute65"])
            check(r["resume_index"] == 0)
        else:
            check(not r["final_admit"] and not r["compute65"])
        if case == "eof":
            ordered(r["claim_end"], r["poll_begin"], r["poll_end"])
            check(r["permit_result"] == 0)
        return events
    ordered(
        r["claim_end"], r["poll_begin"], r["poll_end"], r["final_admit"], r["compute65"]
    )
    check(
        r["series"] == 2
        and r["next_index"] == 1 + int(not hold)
        and r["resume_index"] == 0
    )
    check(r["poll_reads"] >= r["forced_calls"] and r["permit_result"] in (0, 1))
    check(r["forced_calls"] == 2 - r["permit_result"])
    if hold:
        if case != "resume":
            ordered(r["poll_end"], r["grant4"])
            check(r["permit_result"] == 0)
        if r["permit_result"]:
            ordered(r["read4"], r["poll_end"])
    else:
        check(r["permit_result"] == 1 and r["drops"] == 1 and not r["poll_read_data"])
    return events


def row(r, events, pair, mode, case):
    hold = case != "continuous"
    result = {"pair": pair, "first": modes(pair)[0], "mode": mode, "case": case}
    intervals = {
        "full": ("compute64_end", "compute65"),
        "total": ("first", "compute65"),
        "to_claim": ("compute64_end", "claim_begin"),
        "claim": ("claim_begin", "claim_end"),
        "barrier": ("file_entry", "file_start"),
        "file": ("file_start", "file_return"),
        "directory": ("dir_entry", "dir_return"),
        "after": ("claim_end", "compute65"),
        "return_to_poll": ("claim_end", "poll_begin"),
        "forced": ("poll_begin", "poll_end"),
    }
    for metric, (a, b) in intervals.items():
        result[metric + "_ns"] = r[b] - r[a]
    result["outside_io_ns"] = (
        result["full_ns"] - result["file_ns"] - result["directory_ns"]
    )
    for metric, (a, b) in {
        "read": ("hold_start", "read3"),
        "reclaim": ("hold_start", "drop3"),
        "received": ("hold_start", "received3"),
        "capture": ("hold_start", "ack3"),
        "delivery": ("ack3", "received3"),
        "wait_grant": ("received3", "grant4"),
        "grant_read": ("grant4", "read4"),
        "resume": ("grant4", "compute65"),
        "to_compute": ("hold_start", "compute65"),
    }.items():
        result[metric + "_ns"] = r[b] - r[a] if hold else 0
    result.update(
        ack_ns=events[3][4] - r["hold_start"] if hold else 0,
        ack_in_claim=int(hold and events[3][4] < r["claim_end"]),
        received_in_claim=int(hold and r["received3"] < r["claim_end"]),
        received_before_file_return=int(hold and r["received3"] < r["file_return"]),
        grant_in_claim=int(hold and r["grant4"] < r["claim_end"]),
        grant_read_in_claim=int(hold and r["read4"] < r["claim_end"]),
        read_during_file=int(hold and r["file_start"] <= r["read3"] < r["file_return"]),
        received_during_file=int(
            hold and r["file_start"] <= r["received3"] < r["file_return"]
        ),
        permitted=r["permit_result"],
        forced_calls=r["forced_calls"],
    )
    return result


def collect(root):
    plan = json.loads((root / "plan.json").read_bytes())
    check(
        set(plan["binaries"]) == set(MODES) and len(set(plan["binaries"].values())) == 2
    )
    if "checks" in plan:
        check(tuple(plan["checks"]) == CHECKS)
        for case in CHECKS:
            path = root / "0" / case
            verify(
                json.loads((path / "result.json").read_bytes()),
                (path / "events.log").read_bytes(),
                "on",
                case,
            )
        return []
    check(plan["pairs"] == {**dict.fromkeys(CASES, 48), "slow": 12})
    seeds = set()
    rows = []
    for pair in range(48):
        p = root / str(pair)
        seeds.add(digest(p / "initial/ledger.bin"))
        check(len(seeds) == pair + 1)
        for case in (*CASES, "slow"):
            if case == "slow" and pair % 8 not in (0, 3):
                continue
            ledgers = set()
            for mode in modes(pair):
                path = p / f"{case}-{mode}"
                r = json.loads((path / "result.json").read_bytes())
                events = verify(r, (path / "events.log").read_bytes(), mode, case)
                ledgers.add(
                    tuple(
                        digest(path / name) for name in ("ledger.bin", "reopened.bin")
                    )
                )
                rows.append(row(r, events, pair, mode, case))
            check(len(ledgers) == 1)
    return rows


if __name__ == "__main__":
    data = collect(Path(sys.argv[1]))
    if data:
        writer = csv.DictWriter(sys.stdout, list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    else:
        print("checked", len(CHECKS))
