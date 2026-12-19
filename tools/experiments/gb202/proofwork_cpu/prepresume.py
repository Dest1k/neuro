"""Time GRANT after ACK 3 and the optional second HOLD through controller receipt."""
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


SCENARIOS = ("resume", "resume_hold", "resume_split", "resume_alloc")
HERE = Path(__file__).resolve().parent
ISOLATE = HERE.parent / "gapwire_cpu" / "isolate.py"


def rows(output, name):
    return [line.split() for line in output.splitlines() if line.startswith(name + " ")]


def parse(output, scenario, generation, order, pair):
    assert scenario in SCENARIOS
    assert output.startswith("rayon 2\n")

    def only(name):
        found = rows(output, name)
        assert len(found) == 1, name
        return found[0][1:]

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
    assert owner == drop_owner > 0 and not eof
    assert releases in (1, 2) and (releases == 2) == bool(drop1)
    assert not resume or releases == 1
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
    same_read = None
    if scenario != "resume_alloc":
        assert not rows(output, "allocated")
    if resume:
        assert not rows(output, "receipt5")
        completed, authorized, previous = map(int, events[2][2:])
        assert not read5 and previous == 0
        assert read4 <= authorized <= admit <= compute <= done <= completed
        metrics.update(admit_to_compute=compute - admit, compute=compute - grant,
                       compute_done=done - compute, receive_to_compute=compute - received)
    else:
        second = commands[4][1]
        if scenario == "resume_split":
            perm = int(only("perm")[0])
            assert prepare <= perm <= second
        if scenario == "resume_alloc":
            (allocated,) = map(int, only("allocated"))
            (perm,) = map(int, only("perm"))
            # The entire write must fall after successful allocation and
            # before permutation. No assumption about the first chunk.
            assert prepare <= allocated <= second <= commands[4][2] <= perm <= admit
            metrics.update(fill_window=perm - allocated, send_after_alloc=second - allocated,
                           write_to_perm=perm - commands[4][2])
        seen5, ack5 = int(events[2][2]), int(events[2][6])
        assert not compute and not done and second <= read5 <= seen5 <= ack5 <= admit
        received5, together = map(int, only("receipt5"))
        assert together in (0, 1) and ack5 <= received5
        same_read = bool(together)
        assert read4 <= read5 and (not same_read or read4 == read5)
        if drop1:
            assert not same_read and seen5 <= drop1 <= ack5
        metrics.update(grant_to_hold=second - grant, second_read=read5 - second,
                       ack5=ack5 - second, read_to_ack5=ack5 - read5,
                       ack5_received=received5 - second, ack5_to_receive=received5 - ack5,
                       second_admit=admit - second, receive_to_deny=admit - received,
                       second_reclaim=drop1 - second if drop1 else None)

    return {
        "scenario": scenario, "generation": generation, "order": order, "pair": pair,
        "attempt": attempt, "cancelled": stats[5], "next": stats[-1],
        "events": sequence, "releases": releases, "same_read": same_read, "metrics_ns": metrics,
    }


def compare(selected):
    """Report each metric on exactly the pairs where both values exist."""
    columns = collections.defaultdict(list)
    for base, candidate in selected:
        left, right = base["metrics_ns"], candidate["metrics_ns"]
        assert left.keys() == right.keys()
        for key in left:
            if left[key] is not None and right[key] is not None:
                columns[key].append((left[key], right[key]))
    return {
        key: {
            "baseline": statistics.median(a for a, _ in values),
            "candidate": statistics.median(b for _, b in values),
            "median": statistics.median(b - a for a, b in values),
            "candidate_faster": sum(b < a for a, b in values),
            "pairs": len(values),
        }
        for key, values in sorted(columns.items())
    }


def group(record):
    if record["same_read"] is None:
        return "resume"
    return ("joint" if record["same_read"] else "separate") + str(record["releases"])


def collect(baseline, candidate=None, *, interleave=False):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    baseline = baseline.resolve(strict=True)
    candidate = candidate.resolve(strict=True) if candidate else baseline
    records, pairs = [], []
    with tempfile.TemporaryDirectory(prefix="prepresume-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", ISOLATE, baseline, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        for block, scenarios in enumerate((SCENARIOS, SCENARIOS[::-1])):
            for pair in range(4):
                order = (block + pair) % 2 if interleave else block
                for scenario_index, scenario in enumerate(scenarios):
                    generation = f"{(block * 4 + pair) * len(scenarios) + scenario_index + 1:032x}"
                    matched = []
                    for variant in ((0, 1) if order == 0 else (1, 0)):
                        binary = baseline if variant == 0 else candidate
                        work = root / f"order-{order}-pair-{pair}-{scenario}-{variant}"
                        work.mkdir()
                        ledger = work / "job"
                        shutil.copyfile(template, ledger)
                        output = subprocess.run(
                            [sys.executable, "-IBS", ISOLATE, binary, "run", ledger,
                             generation, scenario], cwd=work, stdout=subprocess.PIPE,
                            text=True, timeout=20, check=True,
                        ).stdout
                        record = parse(output, scenario, generation, order, pair)
                        record["variant"] = variant
                        records.append(record)
                        matched.append(record)
                    base, integrated = matched if matched[0]["variant"] == 0 else matched[::-1]
                    metrics = base["metrics_ns"]
                    pairs.append({"scenario": scenario, "order": order, "pair": pair,
                                  "metrics_ns": {metric: integrated["metrics_ns"][metric]
                                                 - metrics[metric] for metric in metrics
                                                 if metrics[metric] is not None
                                                 and integrated["metrics_ns"][metric] is not None}})
    summary = {}
    for scenario in SCENARIOS:
        selected = [r for r in records if r["scenario"] == scenario]
        matched_pairs = []
        by_read = collections.defaultdict(list)
        for i in range(0, len(selected), 2):
            left, right = sorted(selected[i:i + 2], key=lambda r: r["variant"])
            assert (left["variant"], right["variant"]) == (0, 1)
            assert all(left[k] == right[k] for k in ("generation", "order", "pair"))
            matched_pairs.append((left, right))
            by_read[group(left) + "->" + group(right)].append((left, right))
        summary[scenario] = {
            "paired_ns": compare(matched_pairs),
            "by_read_ns": {key: compare(items) for key, items in sorted(by_read.items())},
            "attempts": dict(collections.Counter(str(r["attempt"]) for r in selected)),
            "cancelled": dict(collections.Counter(str(r["cancelled"]) for r in selected)),
            "next": dict(collections.Counter(str(r["next"]) for r in selected)),
        }
    return {
        "schema": "neuro.prepread.v2",
        "max_processes_at_once": 1,
        "interleave": interleave,
        "processes": len(records),
        "records": records,
        "pairs": pairs,
        "summary": summary,
        "binary_sha256": {
            "baseline": hashlib.sha256(baseline.read_bytes()).hexdigest(),
            "candidate": hashlib.sha256(candidate.read_bytes()).hexdigest(),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path, nargs="?")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--interleave", action="store_true",
                        help="reverse baseline/candidate order on alternate pairs within each block")
    args = parser.parse_args()
    text = json.dumps(collect(args.baseline, args.candidate, interleave=args.interleave), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
