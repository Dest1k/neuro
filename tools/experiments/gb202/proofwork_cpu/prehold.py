"""Compare baseline and W prepare-control runs, one process at a time."""
import argparse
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
SCENARIOS = ("cancel", "warm", "eof", "drop_error")
EXPECTED = {
    "cancel": [1, 0, 61440, 0, 0, 1, 1, 0, 0, 1000, 0, 2],
    "warm": [1, 0, 61440, 0, 0, 0, 1, 0, 0, 1000, 0, 1],
    "eof": [0, 0, 0, 0, 0, 1, 0, 0, 0, -1, 0, 1],
    "drop_error": [0, 0, 0, 0, 0, 0, 0, 1, 1, -1, 0, 1],
}


def rows(output, name):
    return [line.split() for line in output.splitlines() if line.startswith(name + " ")]


def parse(output, scenario, generation, variant, order, pair):
    assert output.startswith("rayon 2\n")
    (group,) = rows(output, "group")
    assert group[1:] == [scenario, generation]
    stats = list(map(int, rows(output, "stats")[0][1:]))
    assert stats == EXPECTED[scenario], (scenario, stats)
    metrics = list(map(int, rows(output, "metrics")[0][1:]))
    assert len(metrics) in (8, 12)  # Original fixture and the immediate-resume extension.
    prepare, compute, done, read3, read5, drop0, drop1, read_eof = metrics[:8]
    control = list(map(int, rows(output, "control")[0][1:]))
    prepare_owner, compute_owner, drop_owner, releases, calls = control
    commands = {int(r[1]): (int(r[2]), int(r[3]), int(r[4])) for r in rows(output, "command")}
    closed = rows(output, "closed")
    result = {"scenario": scenario, "generation": generation, "variant": variant,
              "order": order, "pair": pair, "metrics_ns": {}}
    if scenario == "cancel":
        assert prepare_owner == compute_owner == drop_owner and releases == calls == 1
        assert 0 < prepare <= commands[3][0] <= read3 <= drop0
        assert compute > commands[4][0] and done >= compute and not read5 and not drop1 and not read_eof
        ack = next(int(r[6]) for r in rows(output, "NDRAIN2") if r[1] == "3")
        assert drop0 <= ack and rows(output, "NRESUME1")[0][1] == "4"
        result["metrics_ns"] = {
            "read": read3 - commands[3][0], "reclaim": drop0 - commands[3][0],
            "ack": ack - commands[3][0], "hot_compute": compute - commands[4][0],
            "prepare_to_read": read3 - prepare,
        }
    elif scenario == "warm":
        assert prepare_owner == compute_owner and not drop_owner and not releases and calls == 1
        assert 0 < prepare < compute and done >= compute
        assert not read3 and not drop0 and not read_eof
        result["metrics_ns"] = {"prepare": compute - commands[2][0]}
    elif scenario == "eof":
        assert prepare_owner == drop_owner and not compute_owner and releases == 1 and not calls
        assert len(closed) == 1 and read_eof >= int(closed[0][1])
        close_event = next(int(r[2]) for r in rows(output, "NPIPE1") if r[1] == "CLOSED")
        assert read_eof <= close_event <= drop0 and not compute
        result["metrics_ns"] = {
            "read": read_eof - int(closed[0][1]), "reclaim": drop0 - int(closed[0][1]),
        }
    else:
        assert prepare_owner == drop_owner and not compute_owner and releases == 1 and not calls
        assert 0 < prepare <= commands[3][0] <= read3 <= drop0 and not compute
        assert not rows(output, "NDRAIN2") or all(r[1] != "3" for r in rows(output, "NDRAIN2"))
        result["metrics_ns"] = {
            "read": read3 - commands[3][0], "reclaim": drop0 - commands[3][0],
            "prepare_to_read": read3 - prepare,
        }
    return result


def collect(baseline, candidate):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    baseline = baseline.resolve(strict=True)
    candidate = candidate.resolve(strict=True)
    records, pairs = [], []
    with tempfile.TemporaryDirectory(prefix="prehold-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", ISOLATE, baseline, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        for scenario_index, scenario in enumerate(SCENARIOS):
            for order, variants in enumerate(((0, 1), (1, 0))):
                for pair in range(2):
                    generation = f"{scenario_index * 4 + order * 2 + pair + 1:032x}"
                    matched = []
                    for variant in variants:
                        work = root / f"{scenario}-{order}-{pair}-{variant}"
                        work.mkdir()
                        ledger = work / "job"
                        shutil.copyfile(template, ledger)
                        binary = baseline if variant == 0 else candidate
                        output = subprocess.run(
                            [sys.executable, "-IBS", ISOLATE, binary, "run", ledger,
                             generation, scenario], cwd=work, stdout=subprocess.PIPE,
                            text=True, timeout=20, check=True,
                        ).stdout
                        record = parse(output, scenario, generation, variant, order, pair)
                        records.append(record)
                        matched.append(record)
                    base, integrated = ((matched[0], matched[1]) if matched[0]["variant"] == 0
                                        else (matched[1], matched[0]))
                    pairs.append({"scenario": scenario, "order": order, "pair": pair,
                                  "metrics_ns": {metric: integrated["metrics_ns"][metric]
                                                 - base["metrics_ns"][metric]
                                                 for metric in base["metrics_ns"]}})

    metrics = sorted({metric for record in records for metric in record["metrics_ns"]})
    median = {}
    for scenario in SCENARIOS:
        for name, variant in (("baseline", 0), ("candidate", 1)):
            selected = [r for r in records if r["scenario"] == scenario and r["variant"] == variant]
            for metric in metrics:
                values = [r["metrics_ns"][metric] for r in selected if metric in r["metrics_ns"]]
                if values:
                    median.setdefault(scenario, {}).setdefault(name, {})[metric] = statistics.median(values)
    delta = {}
    for scenario in SCENARIOS:
        for metric in metrics:
            values = [p["metrics_ns"][metric] for p in pairs
                      if p["scenario"] == scenario and metric in p["metrics_ns"]]
            if values:
                delta.setdefault(scenario, {})[metric] = {
                    "median_ns": statistics.median(values),
                    "candidate_faster": sum(value < 0 for value in values),
                    "pairs": len(values),
                }
    return {
        "schema": "neuro.prehold.v1",
        "max_processes_at_once": 1,
        "processes": len(records),
        "records": records,
        "pairs": pairs,
        "median_metrics_ns": median,
        "candidate_minus_baseline": delta,
        "binary_sha256": {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in (("baseline", baseline), ("candidate", candidate))
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(collect(args.baseline, args.candidate), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
