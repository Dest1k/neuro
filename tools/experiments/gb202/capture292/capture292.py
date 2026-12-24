# SPDX-License-Identifier: MIT
"""Measure first-pause audit stages and exact report-state alternatives on CPU."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from types import SimpleNamespace
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fence289"))
from fence289 import (_exec, _frame, _read_verified, load_engine, make_case,
                      checkpoint)

B56_SHA256 = "41d1e7253038b886e896ce9ee909266831f73ced445c986e3b265bf16e528d0a"


def load_b56(bench_path, worker_path):
    engine = load_engine(bench_path, worker_path, worker_digest=B56_SHA256)
    engine.scope["SimpleNamespace"] = SimpleNamespace
    _exec(_read_verified(worker_path, B56_SHA256), ("refresh291",), engine.scope)
    engine.refresh291 = engine.scope["refresh291"]
    engine.metrics = {name: 0 for name in ("commands", "record_bytes", "progress", "frozen")}
    engine.frozen_bytes = 0
    for name in ("_commands", "_record_bytes", "_progress"):
        original = engine.scope[name]
        metric = name[1:]

        def timed(*args, _original=original, _metric=metric, **kwargs):
            started = time.perf_counter_ns()
            result = _original(*args, **kwargs)
            engine.metrics[_metric] += time.perf_counter_ns() - started
            return result

        engine.scope[name] = timed
    engine.audit._progress = engine.scope["_progress"]
    original_frozen = engine.scope["frozen"]

    def timed_frozen(report):
        started = time.perf_counter_ns()
        result = original_frozen(report)
        engine.metrics["frozen"] += time.perf_counter_ns() - started
        engine.frozen_bytes += len(result)
        return result

    engine.scope["frozen"] = timed_frozen
    engine.frozen = timed_frozen
    return engine


def pad_frames(report, count, root):
    if count < 0:
        raise ValueError("invalid frame padding")
    padding = [_frame(index, 2, 2, 1000, 0, "warmup")
               for index in range(1, count + 1)]
    positive, hold = report["frames"]
    positive = dict(positive, sequences={str(rank): count + 1 for rank in range(4)})
    hold = dict(hold, sequences={str(rank): count + 2 for rank in range(4)})
    report["frames"] = [*padding, positive, hold]
    report["phases"][0]["frame"] = count + 1
    report["second"]["frame"] = count + 1
    reads = report["phases"][0]["reads"]
    for key, record in reads.items():
        path = Path(root) / key / "output"
        old_drain, _, remainder = path.read_bytes().partition(b"\n")
        fields = old_drain.split()
        fields[1] = str(count + 2).encode()
        drain = b" ".join(fields) + b"\n"
        path.write_bytes(drain + remainder)
        record.update(end_offset=len(drain), line_sha256=sha256(drain).hexdigest())
    report["second"]["reads"] = reads


def metrics(engine, total_ns):
    result = dict(engine.metrics)
    result["other_ns"] = total_ns - sum(result.values())
    result["frozen_bytes"] = engine.frozen_bytes
    result["total_ns"] = total_ns
    return result


def measure_pair(engine, root, report, begin):
    for name in engine.metrics:
        engine.metrics[name] = 0
    engine.frozen_bytes = 0
    started = time.perf_counter_ns()
    saved = checkpoint(engine, root, report, begin)
    pause_ns = time.perf_counter_ns() - started
    pause = metrics(engine, pause_ns)
    for name in engine.metrics:
        engine.metrics[name] = 0
    engine.frozen_bytes = 0
    started = time.perf_counter_ns()
    assert engine.refresh291(Path(root), report, begin, saved, engine.audit) is True
    still_ns = time.perf_counter_ns() - started
    still = metrics(engine, still_ns)
    return pause, still


def typed_equal(left, right):
    if type(left) is not type(right):
        return False
    if type(left) is float:
        raise ValueError("float leaves require marshal")
    if isinstance(left, dict):
        return (len(left) == len(right)
                and all(typed_equal(lk, rk) and typed_equal(lv, rv)
                        for (lk, lv), (rk, rv) in zip(left.items(), right.items())))
    if isinstance(left, (list, tuple)):
        return (len(left) == len(right)
                and all(typed_equal(a, b) for a, b in zip(left, right)))
    return left == right


def plain_state(report):
    data = report.copy()
    data.pop("fresh_begin_ns", None)
    data.pop("fresh_end_ns", None)
    return data


def typed_pair(report):
    saved = deepcopy(plain_state(report))
    return typed_equal(plain_state(report), saved) and typed_equal(plain_state(report), saved)


def small_state(report):
    return (report["second"]["epoch"], report["phases"][-1]["name"],
            tuple(sorted(report["drain_generations"].items())))


def state_case(frozen, name, saved, current):
    old = plain_state(saved)
    new = plain_state(current)
    small_saved, small_current = small_state(saved), small_state(current)
    return dict(name=name,
                marshal_changed=frozen(saved) != frozen(current),
                typed_changed=not typed_equal(old, new),
                small_changed=small_saved != small_current,
                dict_changed=old != new)


def state_cases(frozen, report):
    saved = deepcopy(report)
    cases = [state_case(frozen, "unchanged", saved, report)]
    for name in ("delivery", "second_epoch", "worker_state", "older_frame"):
        current = deepcopy(saved)
        if name == "delivery":
            current["deliveries"] = [dict(rid="previous", epoch=0, perf_ns=999)]
        elif name == "second_epoch":
            current["second"]["epoch"] += 1
        elif name == "worker_state":
            current["phases"][-1]["workers"]["0"]["last_tiles"] += 1
        else:
            current["frames"][0]["start_ns"] += 1
        cases.append(state_case(frozen, name, saved, current))
    current = deepcopy(saved)
    saved_bool = deepcopy(saved)
    saved_bool["second"]["epoch"] = current["second"]["epoch"] = 1
    current["second"]["epoch"] = True
    cases.append(state_case(frozen, "bool_vs_int_epoch", saved_bool, current))
    current = deepcopy(saved)
    current["fresh_begin_ns"] = current.get("fresh_begin_ns", 0) + 1
    current["fresh_end_ns"] = current.get("fresh_end_ns", 0) + 1
    cases.append(state_case(frozen, "fresh_fields_ignored", saved, current))
    reordered = dict(reversed(list(saved.items())))
    cases.append(state_case(frozen, "mapping_order", saved, reordered))
    return cases


def pair_cost(frozen, report, repeats=5):
    results = {}
    for name, call in (("marshal", lambda: (frozen(report), frozen(report), frozen(report))),
                       ("typed", lambda: typed_pair(report))):
        timings = []
        for _ in range(repeats):
            started = time.perf_counter_ns()
            result = call()
            timings.append(time.perf_counter_ns() - started)
            assert result
        results[name + "_ms"] = median(timings) / 1e6
    return results


def run_suite(bench_path, worker_path, root):
    root = Path(root)
    output_series = []
    for rows in (100, 1000, 5000):
        report, outputs, begin = make_case(root / f"rows-{rows}", rows=rows, pending=0)
        engine = load_b56(bench_path, worker_path)
        pause, still = measure_pair(engine, root / f"rows-{rows}", report, begin)
        output_series.append(dict(rows_per_rank=rows, bytes_per_rank=len(outputs["0"]),
                                  pause=pause, still=still,
                                  pair_cost=pair_cost(engine.frozen, report)))
    frame_series = []
    for count in (0, 1000, 5000):
        report, outputs, begin = make_case(root / f"frames-{count}", rows=100, pending=0)
        pad_frames(report, count, root / f"frames-{count}")
        engine = load_b56(bench_path, worker_path)
        pause, still = measure_pair(engine, root / f"frames-{count}", report, begin)
        frame_series.append(dict(extra_frames=count,
                                 bytes_per_rank=(root / f"frames-{count}" / "0" / "output").stat().st_size,
                                 pause=pause, still=still,
                                 pair_cost=pair_cost(engine.frozen, report)))
    engine = load_b56(bench_path, worker_path)
    return dict(schema="capture292.v1", output_series=output_series,
                frame_series=frame_series, state_cases=state_cases(engine.frozen, report))


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run_suite(args.bench, args.worker, args.root), sort_keys=True))


if __name__ == "__main__":
    main()
