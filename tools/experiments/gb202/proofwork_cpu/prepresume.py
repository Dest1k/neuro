"""Measure resume after the controller reads NDRAIN2 3, one process at a time."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ISOLATE = HERE.parent / "gapwire_cpu" / "isolate.py"


def rows(output, name):
    return [line.split() for line in output.splitlines() if line.startswith(name + " ")]


def parse(output, scenario, generation, order, pair):
    assert scenario in ("resume", "resume_hold")
    assert output.startswith("rayon 2\n")

    def only(name):
        (line,) = rows(output, name)
        return line[1:]

    assert only("group") == [scenario, generation]
    prepare, compute, done, read3, read5, drop0, drop1, eof, received, read4, admit, admitted = (
        map(int, only("metrics"))
    )
    (attempt,) = map(int, only("attempt"))
    owner, compute_owner, drop_owner, releases, calls = map(int, only("control"))
    stats = list(map(int, only("stats")))
    resume = scenario == "resume"
    assert stats == ([1, 0, 61440, 0, 0, 0, 1, 0, 0, 1000, 0, 1] if resume else
                     [0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1])
    assert owner == drop_owner > 0 and releases == 1 and not drop1 and not eof
    assert (calls, admitted, attempt, compute_owner) == (
        (1, 1, 0, owner) if resume else (0, 0, -1, 0)
    )

    commands = [tuple(map(int, row[1:])) for row in rows(output, "command")]
    rates = [0, 1000, 0, 1000] if resume else [0, 1000, 0, 1000, 0]
    assert [(seq, rate) for seq, _, _, rate in commands] == list(enumerate(rates, 1))
    assert all(0 < start <= end for _, start, end, _ in commands)
    assert all(a[2] <= b[1] for a, b in zip(commands, commands[1:]))
    hold, grant = commands[2][1], commands[3][1]

    events = [line.split() for line in output.splitlines()
              if line.startswith(("NDRAIN", "NRESUME", "NPIPE"))]
    sequence = [" ".join(row[:2]) for row in events]
    assert sequence == ["NDRAIN2 1", "NDRAIN2 3", "NRESUME1 4" if resume else "NDRAIN2 5"]
    for row in events:
        if row[0] == "NDRAIN2":
            assert len(row) == 9 and row[-1] == generation
            assert row[3:6] == ["0"] * 3 and row[7] == "0"
            assert 0 < int(row[2]) <= int(row[6])
    assert commands[0][1] <= int(events[0][6]) <= commands[1][1]
    seen3, ack3 = int(events[1][2]), int(events[1][6])
    assert commands[1][1] <= prepare <= hold <= read3 <= seen3 <= drop0 <= ack3 <= received <= grant
    assert grant <= read4 <= admit
    metrics = {
        "ack_internal": ack3 - hold,
        "ack_received": received - hold,
        "ack_to_receive": received - ack3,
        "grant_after_receive": grant - received,
        "read_hold": read3 - hold,
        "reclaim": drop0 - hold,
        "reread": read4 - grant,
        "admit": admit - grant,
        "read_to_admit": admit - read4,
    }
    if resume:
        completed, authorized, previous = map(int, events[2][2:])
        assert not read5 and previous == 0
        assert read4 <= authorized <= admit <= compute <= done <= completed
        metrics.update(admit_to_compute=compute - admit, compute=compute - grant,
                       compute_done=done - compute, receive_to_compute=compute - received)
    else:
        second = commands[4][1]
        seen5, ack5 = int(events[2][2]), int(events[2][6])
        assert not compute and not done and second <= read5 <= seen5 <= ack5 <= admit
        assert read4 <= read5
        metrics.update(grant_to_hold=second - grant, second_read=read5 - second,
                       ack5=ack5 - second, read_to_ack5=ack5 - read5,
                       second_admit=admit - second, receive_to_deny=admit - received)

    return {
        "scenario": scenario, "generation": generation, "order": order, "pair": pair,
        "attempt": attempt, "cancelled": stats[5], "next": stats[-1],
        "events": sequence, "releases": releases, "metrics_ns": metrics,
    }


def collect(binary):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    binary = binary.resolve(strict=True)
    records = []
    with tempfile.TemporaryDirectory(prefix="prepresume-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", ISOLATE, binary, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        for order, scenarios in enumerate((("resume", "resume_hold"), ("resume_hold", "resume"))):
            for pair in range(4):
                for scenario_index, scenario in enumerate(scenarios):
                    generation = f"{order * 8 + pair * 2 + scenario_index + 1:032x}"
                    work = root / f"order-{order}-pair-{pair}-{scenario}"
                    work.mkdir()
                    ledger = work / "job"
                    shutil.copyfile(template, ledger)
                    output = subprocess.run(
                        [sys.executable, "-IBS", ISOLATE, binary, "run", ledger,
                         generation, scenario], cwd=work, stdout=subprocess.PIPE,
                        text=True, timeout=20, check=True,
                    ).stdout
                    records.append(parse(output, scenario, generation, order, pair))
    summary = {}
    for scenario in ("resume", "resume_hold"):
        selected = [r for r in records if r["scenario"] == scenario]
        metrics = sorted({m for r in selected for m in r["metrics_ns"] if r["metrics_ns"][m] is not None})
        summary[scenario] = {
            "median_metrics_ns": {
                metric: statistics.median(r["metrics_ns"][metric] for r in selected
                                          if r["metrics_ns"][metric] is not None)
                for metric in metrics
            },
            "attempts": dict(collections.Counter(str(r["attempt"]) for r in selected)),
            "cancelled": dict(collections.Counter(str(r["cancelled"]) for r in selected)),
            "next": dict(collections.Counter(str(r["next"]) for r in selected)),
        }
    return {
        "schema": "neuro.prepresume.v2",
        "max_processes_at_once": 1,
        "processes": len(records),
        "records": records,
        "summary": summary,
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(collect(args.binary), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
