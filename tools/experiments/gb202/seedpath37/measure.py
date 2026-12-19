"""Read the captured ROLLCOST14 extension. No launches or server access."""

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))
from fleet_drain import _record_bytes
from run import SCENARIOS, digest, order

GENERATION = "0123456789abcdef0123456789abcdef"
MARKS = (
    "last",
    "file_in",
    "file_out",
    "dir_in",
    "dir_out",
    "poll_in",
    "poll_out",
    "cleared",
    "released",
    "ready",
    "admitted",
    "next",
)
FRAMES = ("hold_start", "read3", "drop3", "ack3", "received3", "grant4", "read4")
CANCEL = ("denied", "cancel_in", "cancel_out", "retry_in", "retry_out")


def require(ok):
    if not ok:
        raise ValueError("inconsistent series transition")


def ordered(*values):
    require(
        all(type(x) is int and x > 0 for x in values)
        and tuple(sorted(values)) == values
    )


def verify(r, raw, mode, scenario):
    count = {"continuous": 12, "first": 1, "repeat": 2, "late": 12}[scenario]
    hold = scenario != "continuous"
    calls = 64 * count + (1 if hold else 2)
    require(
        mode in ("stock", "seed")
        and r["scenario"] == scenario
        and r["schema"] == "neuro.seedpath37.v1"
    )
    require(
        all(
            type(v) is int
            for k, v in r.items()
            if k not in ("scenario", "schema", "edges")
        )
    )
    require(
        r["series"] == count + 1
        and r["next_index"] == 2
        and r["attempts"] == r["calls"] == calls
    )
    require(
        r["tiles"] == calls * 61440
        and r["cancelled"] == int(hold)
        and r["drops"] == 1 + int(hold)
    )
    require(
        r["admit_calls"] == calls + int(hold)
        and r["forced_calls"] == len(r["edges"]) == count
    )
    require(r["calls_at_ack"] == (64 * count if hold else -1))
    commands = {2: (0, 0, 1000)}
    snapshots = {1: 0}
    if hold:
        commands.update({3: (r["hold_start"], 0, 0), 4: (r["grant4"], 0, 1000)})
        snapshots[3] = 64 * count * 61440
    else:
        require(all(r[k] == 0 for k in FRAMES))
    events, actual = _record_bytes(raw, commands, generation=GENERATION)
    require(
        actual == snapshots
        and events.keys() == commands.keys()
        and len(raw.splitlines()) == len(commands) + 1
    )
    ordered(events[2][1], r["first_call"], events[2][0])
    prev = events[2][0]
    for i, e in enumerate(r["edges"], 1):
        require(all(type(x) is int for x in e.values()))
        ordered(prev, *(e[k] for k in MARKS))
        prev = e["next"]
        require(e["success"] == (min(2, i) if mode == "seed" else 0))
        if not hold or i < count:
            require(e["rewrites"] == 0 and all(e[k] == 0 for k in CANCEL))
            continue
        seen, admit, submit, done, ack = events[3]
        ordered(events[2][0], admit, submit, e["last"], done, e["file_in"])
        ordered(
            e["cleared"],
            r["hold_start"],
            e["released"],
            r["read3"],
            seen,
            r["drop3"],
            ack,
            r["ack3"],
            r["received3"],
            r["grant4"],
            r["read4"],
        )
        require(e["rewrites"] == 2)
        ordered(
            e["ready"],
            e["denied"],
            e["cancel_in"],
            e["cancel_out"],
            r["grant4"],
            r["read4"],
            e["retry_in"],
            e["retry_out"],
            events[4][1],
            e["admitted"],
            r["last_call"],
            e["next"],
            events[4][0],
        )
        ordered(r["ack3"], e["denied"])
    if not hold:
        ordered(prev, r["last_call"])
    return events


def rows(r, pair, mode, scenario, events):
    for i, e in enumerate(r["edges"], 1):
        hold = scenario != "continuous" and i == len(r["edges"])
        yield {
            "pair": pair,
            "first": order(pair)[0],
            "mode": mode,
            "scenario": scenario,
            "edge": i,
            "success": e["success"],
            "hold": int(hold),
            "gap_ns": e["next"] - e["last"],
            "to_dir_ns": e["dir_out"] - e["last"],
            "file_sync_ns": e["file_out"] - e["file_in"],
            "dir_sync_ns": e["dir_out"] - e["dir_in"],
            "poll_ns": e["poll_out"] - e["poll_in"],
            "after_poll_ns": e["next"] - e["poll_out"],
            "replay_ns": e["ready"] - e["released"],
            "barrier_ns": e["released"] - e["cleared"],
            "hold_wake_ns": e["released"] - r["hold_start"] if hold else 0,
            "hold_read_ns": r["read3"] - r["hold_start"] if hold else 0,
            "hold_seen_ns": events[3][0] - r["hold_start"] if hold else 0,
            "hold_ack_ns": events[3][4] - r["hold_start"] if hold else 0,
            "hold_capture_ns": r["ack3"] - r["hold_start"] if hold else 0,
            "hold_received_ns": r["received3"] - r["hold_start"] if hold else 0,
            "hold_denied_ns": e["denied"] - r["hold_start"] if hold else 0,
            "ack_before_ready": int(hold and events[3][4] < e["ready"]),
            "read_before_ready": int(hold and r["read3"] < e["ready"]),
            "cancel_sync_ns": e["cancel_out"] - e["cancel_in"],
            "retry_sync_ns": e["retry_out"] - e["retry_in"],
            "grant_next_ns": e["next"] - r["grant4"] if hold else 0,
            "first_last_ns": r["last_call"] - r["first_call"] if i == 1 else 0,
        }


def collect(work):
    plan = json.loads((work / "plan.json").read_text())
    require(len(set(plan["binaries"].values())) == 2)
    seeds = set()
    for pair in range(plan["pairs"]):
        root = work / str(pair)
        seeds.add(digest(root / "initial/ledger.bin"))
        require(len(seeds) == pair + 1)
        for scenario in ("late",) if plan.get("late") else SCENARIOS:
            ledgers = set()
            for mode in order(pair):
                path = root / f"{scenario}-{mode}"
                r = json.loads((path / "result.json").read_text())
                events = verify(r, (path / "events.log").read_bytes(), mode, scenario)
                ledgers.add(
                    (digest(path / "ledger.bin"), digest(path / "reopened.bin"))
                )
                yield from rows(r, pair, mode, scenario, events)
            require(len(ledgers) == 1)


if __name__ == "__main__":
    data = list(collect(Path(sys.argv[1])))
    out = csv.DictWriter(sys.stdout, list(data[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(data)
