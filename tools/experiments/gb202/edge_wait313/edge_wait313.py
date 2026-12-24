# SPDX-License-Identifier: MIT
"""Compare original, polling and bounded early wake with one shared observer."""
import __future__
from copy import deepcopy
import json
import os
from pathlib import Path
import select
import sys
import threading
import time
from types import SimpleNamespace

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "fence289"),
                str(Path(__file__).resolve().parents[1] / "wait307")]
from fence289 import _exec, _read_verified, load_engine, make_case, checkpoint
from wait307 import B59_SHA256, DRAIN_SHA256, REQUIRE_SHA256, PROGRESS_SHA256
from wait307 import SLEEP_NS, expect, notify_wait, stalled299


def load_edge(bench_path, worker_path):
    package = Path(bench_path).parent
    scope = {}
    _exec(_read_verified(package / "bench_fleet_window.py", REQUIRE_SHA256), ("require",), scope)
    _exec(_read_verified(package / "verify_fleet_window.py", PROGRESS_SHA256), ("_progress",), scope)
    _exec(_read_verified(worker_path, B59_SHA256), ("advance", "progress299"), scope)
    drain_raw = _read_verified(package / "drain_observation.py", DRAIN_SHA256)
    namespace = {}
    exec(compile(drain_raw, "drain_observation.py", "exec"), namespace)
    return SimpleNamespace(scope=scope, advance=scope["advance"],
                           progress=scope["_progress"], progress299=scope["progress299"],
                           observe=namespace["observe"],
                           bench_path=bench_path, worker_path=worker_path)


def initial_case(root):
    report, outputs, begin = make_case(root)
    raw_outputs = {}
    for key in outputs:
        raw = outputs[key]
        drain = raw.splitlines(keepends=True)[0]
        raw_outputs[key] = drain + b"NPROG1 1 0 0\nNPROG1 1006 61440 0\n"
        (root / key / "output").write_bytes(raw_outputs[key])
    return report, raw_outputs, begin


def edge_writer(outputs, delays):
    done = {}
    def append(path, key):
        with path.open("ab") as stream:
            stream.write(b"NPROG1 1007 61440 0\n")
            stream.flush()
        done[key] = time.perf_counter_ns()
    timers = [threading.Timer(delays[key], append, args=(path, key))
              for key, path in outputs.items()]
    for timer in timers:
        timer.start()
    return timers, done


def drain_events(observer):
    for fd in observer.tails:
        for _ in range(16):
            try:
                os.read(fd, 65536)
            except BlockingIOError:
                break
        else:
            if select.select([fd], [], [], 0)[0]:
                raise RuntimeError("inotify event overflow")


def reset_outputs(outputs, initial, observer):
    for key, path in outputs.items():
        path.write_bytes(initial[key])
    drain_events(observer)


def model_cost(iterations):
    value = 0
    for index in range(iterations):
        value = (value + index * index) % 1_000_003
    return value


def variant(wait, name, outputs, edge, *, poll_seconds, observer, cost_iterations):
    prior = {}
    counts = dict(loops=0, reads=0, ready_calls=0, current_calls=0,
                  selects=0, notifications=0, fallbacks=0, check_ns=0)
    paths = tuple(outputs.values())
    complete = {}

    def read(path):
        counts["reads"] += 1
        raw = path.read_bytes()
        complete[path] = raw.endswith(b"\n")
        return raw

    def checked(name):
        started = time.perf_counter_ns()
        counts[name] += 1
        value = model_cost(cost_iterations)
        counts["check_ns"] += time.perf_counter_ns() - started
        return value

    started_cpu = time.process_time_ns()
    while True:
        counts["loops"] += 1
        expect(counts["loops"] <= 10_000, "unbounded ready loop")
        checked("ready_calls")
        checked("current_calls")
        if name == "notify":
            ready, stalled_path = stalled299(wait, paths, edge, prior, read)
        else:
            ready = wait.progress299(paths, edge, prior, wait.progress, read)
        if ready and not all(complete.get(path) for path in paths):
            ready = False
            if name == "notify" and stalled_path is None:
                stalled_path = next(path for path in paths if not complete[path])
        if ready:
            counts["cpu_ns"] = time.process_time_ns() - started_cpu
            counts["detected_ns"] = time.perf_counter_ns()
            return counts
        if name == "notify":
            counts["selects"] += 1
            status, _error = notify_wait(observer, stalled_path.parent.name,
                time.perf_counter_ns() + SLEEP_NS,
                sleep_fn=lambda seconds: time.sleep(min(seconds, poll_seconds)))
            if status == "notified":
                counts["notifications"] += 1
            elif status == "fallback":
                counts["fallbacks"] += 1
        else:
            time.sleep(poll_seconds)


def timed_variant(wait, name, outputs, delays, *, observer, poll_seconds, cost_iterations):
    started = time.perf_counter_ns()
    timers, done = edge_writer(outputs, delays)
    start_ns = time.perf_counter_ns() - started
    started = time.perf_counter_ns()
    try:
        counts = variant(wait, name, outputs, 1005, poll_seconds=poll_seconds,
                         observer=observer, cost_iterations=cost_iterations)
    finally:
        wait_ns = time.perf_counter_ns() - started
        join_started = time.perf_counter_ns()
        for timer in timers:
            timer.join()
        join_ns = time.perf_counter_ns() - join_started
    counts["start_ns"] = start_ns
    counts["wait_ns"] = wait_ns
    counts["join_ns"] = join_ns
    counts["cycle_ns"] = start_ns + wait_ns + join_ns
    counts["detect_delay_ns"] = max(0, counts["detected_ns"] - max(done.values()))
    return counts


def full_replay(wait, root, raw_outputs, report, begin):
    engine = load_engine(wait.bench_path, wait.worker_path, worker_digest=B59_SHA256)
    engine.scope["SimpleNamespace"] = SimpleNamespace
    _exec(_read_verified(wait.worker_path, B59_SHA256), ("refresh291",), engine.scope)
    engine.refresh291 = engine.scope["refresh291"]
    for key, raw in raw_outputs.items():
        path = Path(root) / key / "output"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    expected = deepcopy(report)
    expected["phases"][-1]["last_ns"] = begin
    engine.full(Path(root), expected)
    actual = deepcopy(report)
    saved = checkpoint(engine, root, actual, begin)
    fast = engine.refresh291(Path(root), actual, begin, saved, engine.audit)
    expect(fast is True and actual == expected, "full replay or prefix mismatch")
    return fast, actual


def group_trial(wait, root, delays, order, cost_iterations):
    report, initial, begin = initial_case(root)
    outputs = {key: root / key / "output" for key in initial}
    setup_started = time.perf_counter_ns()
    manager = wait.observe(outputs)
    observer = manager.__enter__()
    setup_ns = time.perf_counter_ns() - setup_started
    rows = []
    final_outputs = {}
    try:
        for index, name in enumerate(order):
            reset_outputs(outputs, initial, observer)
            counts = timed_variant(wait, name, outputs, delays, observer=observer,
                poll_seconds=0.001 if name == "poll" else 0.005,
                cost_iterations=cost_iterations)
            counts.update(order_index=index, variant=name)
            rows.append(counts)
            final_outputs[name] = {key: path.read_bytes() for key, path in outputs.items()}
    finally:
        cleanup_started = time.perf_counter_ns()
        manager.__exit__(None, None, None)
        cleanup_ns = time.perf_counter_ns() - cleanup_started
    replay = {}
    for name, raw in final_outputs.items():
        replay_root = root / ("replay-" + name)
        replay_root.mkdir(parents=True, exist_ok=True)
        fast, _ = full_replay(wait, replay_root, raw, report, begin)
        replay[name] = fast
    return rows, setup_ns, cleanup_ns, replay


def summarize(raw):
    expected = {"start_ns", "wait_ns", "join_ns", "cycle_ns", "detect_delay_ns",
                "cpu_ns", "check_ns", "loops", "ready_calls", "current_calls"}
    for row in raw:
        expect(expected <= row.keys(), "incomplete raw trial")
        expect(row["cycle_ns"] == row["start_ns"] + row["wait_ns"] + row["join_ns"],
               "cycle does not equal start+wait+join")
        expect(row["detect_delay_ns"] >= 0 and row["cpu_ns"] >= 0 and row["check_ns"] >= 0,
               "negative raw timing")
        expect(row["ready_calls"] == row["current_calls"] == row["loops"],
               "ready/current loop mismatch")
        expect(row["loops"] >= 1 and row["reads"] >= 4, "incomplete ranks")
    result = {}
    for variant in ("original", "poll", "notify"):
        rows = [row for row in raw if row["variant"] == variant]
        expect(len(rows) == 6, "expected six trials per variant")
        ordered = sorted(rows, key=lambda row: row["wait_ns"])
        result[variant] = dict(
            wait_ms=ordered[-1]["wait_ns"] / 1e6,
            cycle_ms=sorted(row["cycle_ns"] for row in rows)[-1] / 1e6,
            detect_delay_ms=sorted(row["detect_delay_ns"] for row in rows)[-1] / 1e6,
            cpu_ms=sorted(row["cpu_ns"] for row in rows)[-1] / 1e6,
            check_ms=sorted(row["check_ns"] for row in rows)[-1] / 1e6,
            loops=sorted(row["loops"] for row in rows)[-1],
            reads=sorted(row["reads"] for row in rows)[-1],
            selects=sorted(row["selects"] for row in rows)[-1],
            notifications=sorted(row["notifications"] for row in rows)[-1],
            fallbacks=sorted(row["fallbacks"] for row in rows)[-1],
        )
    return result


def run_suite(bench_path, worker_path, root):
    wait = load_edge(bench_path, worker_path)
    root = Path(root)
    scenarios = {
        "immediate": {key: 0 for key in map(str, range(4))},
        "before-first-sleep": {key: 0.003 for key in map(str, range(4))},
        "beyond-two-sleeps": {key: 0.012 for key in map(str, range(4))},
        "staggered": {"0": 0.020, "1": 0.002, "2": 0.002, "3": 0.002},
    }
    variants = ("original", "poll", "notify")
    orders = (("original", "poll", "notify"),
              ("original", "notify", "poll"),
              ("poll", "original", "notify"),
              ("poll", "notify", "original"),
              ("notify", "original", "poll"),
              ("notify", "poll", "original"))
    series = []
    for scenario, delays in scenarios.items():
        for cost_iterations in (0, 2000):
            raw, setup, cleanup, replay = [], [], [], {}
            for group, order in enumerate(orders):
                root_case = root / scenario / str(cost_iterations) / str(group)
                rows, setup_ns, cleanup_ns, group_replay = group_trial(
                    wait, root_case, delays, order, cost_iterations)
                raw.extend(rows)
                setup.append(setup_ns)
                cleanup.append(cleanup_ns)
                replay.update(group_replay)
            expect(all(value is True for value in replay.values()), "replay failed")
            series.append(dict(scenario=scenario, cost_iterations=cost_iterations,
                               summary=summarize(raw), raw=raw,
                               observer_setup_ms=max(setup) / 1e6,
                               observer_cleanup_ms=max(cleanup) / 1e6,
                               replay=replay))
    return dict(schema="edge_wait313.v1",
                order_coverage=dict(mode="all_six_permutations_once",
                                    raw_order_preserved=True,
                                    orders=[list(order) for order in orders],
                                    second_position_counts={"original": 2, "poll": 2, "notify": 2}),
                series=series)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run_suite(args.bench, args.worker, args.root)
    raw = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_text(raw, encoding="utf-8")
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
