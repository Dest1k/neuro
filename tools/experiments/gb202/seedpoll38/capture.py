"""Recheck the original SEEDPATH37 evidence first, then attribute reads by phase."""

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "seedpath37"))
import measure as base

MODES = ("off", "on")
COUNTS = {"continuous": 12, "first": 1, "repeat": 2}


def verify(record, raw, mode, scenario):
    require, ordered = base.require, base.ordered
    require(mode in MODES and scenario in COUNTS)
    events = base.verify(record, raw, "seed", scenario)
    for i, e in enumerate(record["edges"], 1):
        hold = scenario != "continuous" and i == COUNTS[scenario]
        require(
            e["early_grant"] == 1 and e["early_data"] == 0 and e["early_empty"] == 1
        )
        ordered(e["ready"], e["final_in"], e["denied"] if hold else e["admitted"])
        require(e["retry_empty"] == int(hold) and e["retry_data"] == 0)
        if mode == "on":
            ordered(e["released"], e["fresh_in"], e["fresh_out"], e["ready"])
            require(e["fresh_grant"] == int(not hold))
            require(e["fresh_data"] == int(hold) and e["fresh_empty"] == int(not hold))
            if hold:
                ordered(e["fresh_in"], record["read3"], record["ack3"], e["fresh_out"])
        else:
            require(e["fresh_grant"] == -1)
            require(
                all(
                    e[k] == 0
                    for k in ("fresh_in", "fresh_out", "fresh_empty", "fresh_data")
                )
            )
        # The periodic service may have read the HOLD earlier on a slow replay.
        at_final = hold and record["read3"] >= e["final_in"]
        require(
            e["final_data"] == int(at_final) and e["final_empty"] == int(not at_final)
        )
        if at_final:
            ordered(e["final_in"], record["read3"], record["ack3"], e["denied"])
    return events


def collect(work):
    plan = json.loads((work / "plan.json").read_bytes())
    base.require(
        not plan["late"]
        and set(plan["binaries"]) == set(MODES)
        and len(set(plan["binaries"].values())) == 2
    )
    seeds = set()
    for pair in range(plan["pairs"]):
        root = work / str(pair)
        seeds.add(base.digest(root / "initial/ledger.bin"))
        base.require(len(seeds) == pair + 1)
        modes = MODES[::-1] if pair % 2 else MODES
        for scenario in COUNTS:
            ledgers = set()
            for mode in modes:
                path = root / f"{scenario}-{mode}"
                r = json.loads((path / "result.json").read_bytes())
                events = verify(r, (path / "events.log").read_bytes(), mode, scenario)
                ledgers.add(
                    tuple(
                        base.digest(path / name)
                        for name in ("ledger.bin", "reopened.bin")
                    )
                )
                for row, e in zip(
                    base.rows(r, pair, mode, scenario, events), r["edges"], strict=True
                ):
                    yield dict(
                        row,
                        first=modes[0],
                        fresh_ns=e["fresh_out"] - e["fresh_in"],
                        early_to_ready_ns=e["ready"] - e["poll_in"],
                        fresh_data=e["fresh_data"],
                        fresh_empty=e["fresh_empty"],
                        final_data=e["final_data"],
                        received_before_ready=int(
                            row["hold"] and r["received3"] < e["ready"]
                        ),
                        hold_next_ns=e["next"] - r["hold_start"] if row["hold"] else 0,
                    )
            base.require(len(ledgers) == 1)


if __name__ == "__main__":
    data = list(collect(Path(sys.argv[1])))
    out = csv.DictWriter(sys.stdout, list(data[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(data)
