# SPDX-License-Identifier: MIT
import copy
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

STAGES = ("claim", "reserve_first", "reserve_second", "finish_first", "finish_second")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ordered_samples(run):
    stages = run["boundary"] + run["covered"]
    return [item["sample"] for item in stages] + [run["close"]]


def control_facts(data):
    runs = data["runs"]
    return {
        "identical_initial_checkpoints": all(run["same_initial_bytes"] is True for run in runs),
        "identical_final_checkpoints": all(run["same_final_bytes"] is True for run in runs),
        "identical_replacement_patterns": all(
            sample["a"]["replaced"] == sample["b"]["replaced"]
            for run in runs for sample in ordered_samples(run)),
        "alternating_operation_order": all(
            sample["b_first"] is ((run["index"] + operation) % 2 == 1)
            for run in runs for operation, sample in enumerate(ordered_samples(run))),
        "single_use_after_reopen": all(
            run["recovery_next"] == 22 and run["consumed_refusals"] == 6 for run in runs),
    }


def validate(data):
    require(data.get("schema") == "neuro.resume65.v1", "wrong schema")
    require(data.get("status") == "PASS", "failed probe")
    require(data.get("gpu_execution_observed") is False, "GPU observation is out of scope")
    require(data.get("trials") == len(data.get("runs", [])) >= 2, "wrong run count")
    for run in data["runs"]:
        require(run.get("same_initial_bytes") is True, "initial checkpoint asymmetry")
        require(run.get("same_final_bytes") is True, "final checkpoint asymmetry")
        require(run.get("recovery_next") == 22 and run.get("consumed_refusals") == 6,
                "single-use recovery was not checked")
        for phase in ("boundary", "covered"):
            stages = run.get(phase, [])
            require([item.get("name") for item in stages] == list(STAGES), "wrong stage sequence")
            for index, item in enumerate(stages):
                sample = item["sample"]
                a = sample["a"]
                b = sample["b"]
                require(isinstance(a["ns"], int) and a["ns"] >= 0, "invalid duration")
                require(isinstance(b["ns"], int) and b["ns"] >= 0, "invalid duration")
                require(a["replaced"] == b["replaced"], "checkpoint replacement asymmetry")
                expected = phase == "boundary" and index == 1
                require(a["replaced"] is expected, "wrong checkpoint replacement pattern")
        require(run["close"]["a"]["replaced"] is True and
                run["close"]["b"]["replaced"] is True, "exact prefix was not persisted")
        for operation, sample in enumerate(ordered_samples(run)):
            expected_first = (run["index"] + operation) % 2 == 1
            require(sample["b_first"] is expected_first, "operation order was not alternated")


def values(data, phase, arm, stage):
    if stage == "pair_total":
        return [sum(item["sample"][arm]["ns"] for item in run[phase]) for run in data["runs"]]
    return [next(item["sample"][arm]["ns"] for item in run[phase] if item["name"] == stage)
            for run in data["runs"]]


def summarize(data):
    result = {}
    for phase in ("boundary", "covered"):
        result[phase] = {}
        for arm in ("a", "b"):
            result[phase][arm] = {}
            for stage in (*STAGES, "pair_total"):
                samples = values(data, phase, arm, stage)
                result[phase][arm][stage] = {
                    "median_ns": int(statistics.median(samples)),
                    "max_ns": max(samples),
                }
    return result


def main():
    require(len(sys.argv) == 4 and sys.argv[2] == "--trials", "usage: check.py EXECUTABLE --trials N")
    executable = Path(sys.argv[1]).resolve(strict=True)
    require(executable.is_file() and not executable.is_symlink(), "invalid executable")
    env = dict(PATH=os.environ["PATH"], CUDA_VISIBLE_DEVICES="", RAYON_NUM_THREADS="2")
    completed = subprocess.run([executable, "--trials", sys.argv[3]], check=True,
                               capture_output=True, timeout=120, env=env)
    require(not completed.stderr, "unexpected probe stderr")
    lines = completed.stdout.splitlines()
    require(len(lines) == 1, "expected one JSON result")
    data = json.loads(lines[0])
    validate(data)
    mutation = copy.deepcopy(data)
    mutation["runs"][0]["boundary"][1]["sample"]["a"]["replaced"] = False
    try:
        validate(mutation)
    except ValueError:
        mutation_rejected = True
    else:
        raise ValueError("checker accepted asymmetric checkpoint replacement")
    negative_control = control_facts(data)
    negative_control["asymmetry_mutation_rejected"] = mutation_rejected
    require(all(negative_control.values()), "negative control failed")
    result = {
        "schema": "neuro.resume65.summary.v1",
        "status": "PASS",
        "trials": data["trials"],
        "timing": summarize(data),
        "negative_control": negative_control,
        "gpu_execution_observed": False,
    }
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
