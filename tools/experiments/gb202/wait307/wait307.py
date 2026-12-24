# SPDX-License-Identifier: MIT
"""Bounded inotify wakeups for progress299, with unchanged polling fallback."""
import __future__
import importlib.util
from copy import deepcopy
import json
import os
from pathlib import Path
import select
import sys
import threading
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fence289"))
from fence289 import _exec, _read_verified, load_engine, make_case, checkpoint

B59_SHA256 = "26bf528292ec45eac687ef89b1cceefb1cf65ffe6d75ed4e04937a24a51bb4be"
DRAIN_SHA256 = "b4b47c3a2f13e5c1c0cb1db17a3972a15dc09d8ac23d18e52ff714933f9c6fc5"
REQUIRE_SHA256 = "bef8fac04af0de472bc1e3bd27160554913a3b7d00da20a1109c3c387e463296"
PROGRESS_SHA256 = "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605"
SLEEP_NS = 5_000_000


def expect(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def load_wait(bench_path, worker_path):
    package = Path(bench_path).parent
    scope = {}
    _exec(_read_verified(package / "bench_fleet_window.py", REQUIRE_SHA256), ("require",), scope)
    _exec(_read_verified(package / "verify_fleet_window.py", PROGRESS_SHA256), ("_progress",), scope)
    _exec(_read_verified(worker_path, B59_SHA256), ("advance", "progress299"), scope)
    drain_raw = _read_verified(package / "drain_observation.py", DRAIN_SHA256)
    spec = importlib.util.spec_from_file_location("wait307_drain", package / "drain_observation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return SimpleNamespace(scope=scope, advance=scope["advance"],
                           progress=scope["_progress"], progress299=scope["progress299"],
                           observe=module.observe,
                           bench_path=bench_path, worker_path=worker_path)


def stalled299(wait, outputs, edge, prior, read):
    paths = tuple(outputs)
    if len(paths) != 4 or len(set(paths)) != 4:
        raise ValueError("invalid progress ranks")
    def parse(raw):
        return wait.progress(raw, {})
    for path in paths:
        state = wait.advance(parse, prior.get(path), read(path), edge)
        prior[path] = state
        if state[4] < 2:
            return False, path
    return True, None


def notify_wait(observer, key, deadline, *, clock=time.perf_counter_ns,
                select_fn=select.select, read_fn=os.read, sleep_fn=time.sleep):
    remaining = deadline - clock()
    if remaining <= 0:
        return "timeout", None
    fd = next(fd for fd, (name, _stream) in observer.tails.items() if name == key)
    try:
        ready = select_fn([fd], [], [], remaining / 1e9)[0]
        if not ready:
            return "timeout", None
        read_fn(fd, 65536)
        return "notified", None
    except (OSError, ValueError) as error:
        remaining = max(0, deadline - clock())
        if remaining > 0:
            sleep_fn(remaining / 1e9)
        return "fallback", type(error).__name__


def initial_outputs(root):
    outputs = {str(rank): Path(root) / str(rank) / "output" for rank in range(4)}
    for path in outputs.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"NPROG1 1005 61440 0\n")
    return outputs


def writer(outputs, delays):
    def append(path):
        with path.open("ab") as stream:
            stream.write(b"NPROG1 1006 61440 0\n")
            stream.flush()
    timers = [threading.Timer(delays[key], append, args=(path,))
              for key, path in outputs.items()]
    for timer in timers:
        timer.start()
    return timers


def variant(wait, name, outputs, edge, *, poll_seconds, observer=None):
    prior = {}
    counts = dict(loops=0, reads=0, ready_calls=0, current_calls=0,
                  selects=0, notifications=0, fallbacks=0)
    paths = tuple(outputs.values())

    def read(path):
        counts["reads"] += 1
        return path.read_bytes()

    def ready_check():
        counts["ready_calls"] += 1
        return True

    def current_check():
        counts["current_calls"] += 1
        return True

    while True:
        counts["loops"] += 1
        expect(counts["loops"] <= 10_000, "unbounded ready loop")
        expect(ready_check(), "ready check failed")
        expect(current_check(), "bridge check failed")
        if name == "notify":
            ready, stalled_path = stalled299(wait, paths, edge, prior, read)
        else:
            ready = wait.progress299(paths, edge, prior, wait.progress, read)
        if ready:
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


def timed_trial(wait, name, outputs, delays, *, poll_seconds):
    setup_started = time.perf_counter_ns()
    observer = None
    if name == "notify":
        manager = wait.observe(outputs)
        observer = manager.__enter__()
    setup_ns = time.perf_counter_ns() - setup_started
    started = time.perf_counter_ns()
    try:
        timers = writer(outputs, delays)
        try:
            counts = variant(wait, name, outputs, 1005, poll_seconds=poll_seconds,
                             observer=observer)
        finally:
            for timer in timers:
                timer.join()
        wait_ns = time.perf_counter_ns() - started
    finally:
        cleanup_started = time.perf_counter_ns()
        if observer is not None:
            manager.__exit__(None, None, None)
        cleanup_ns = time.perf_counter_ns() - cleanup_started
    return dict(variant=name, setup_ns=setup_ns, wait_ns=wait_ns,
                cleanup_ns=cleanup_ns, total_ns=setup_ns + wait_ns + cleanup_ns,
                **counts)


def full_replay(wait, root):
    engine = load_engine(wait.bench_path, wait.worker_path, worker_digest=B59_SHA256)
    engine.scope["SimpleNamespace"] = SimpleNamespace
    _exec(_read_verified(wait.worker_path, B59_SHA256), ("refresh291",), engine.scope)
    engine.refresh291 = engine.scope["refresh291"]
    report, outputs, begin = make_case(root)
    expected = deepcopy(report)
    expected["phases"][-1]["last_ns"] = begin
    engine.full(Path(root), expected)
    saved = checkpoint(engine, root, report, begin)
    fast = engine.refresh291(Path(root), report, begin, saved, engine.audit)
    expect(fast is True and report == expected, "full replay or prefix mismatch")
    return dict(name="full-replay-and-prefix", passed=True, fast=fast)


def contracts(wait, root):
    root = Path(root)
    rows = []
    outputs = initial_outputs(root / "order")
    prior = {}
    ready, path = stalled299(wait, list(outputs.values()), 1005, prior,
                             lambda path: path.read_bytes())
    expect(not ready and path == outputs["0"], "first stalled rank mismatch")
    outputs["0"].write_bytes(outputs["0"].read_bytes() + b"NPROG1 1006 61440 0\n")
    ready, path = stalled299(wait, list(outputs.values()), 1005, prior,
                             lambda path: path.read_bytes())
    expect(not ready and path == outputs["1"], "second stalled rank mismatch")
    rows.append(dict(name="ordered-stalled-ranks", passed=True))

    outputs = initial_outputs(root / "between")
    manager = wait.observe(outputs)
    observer = manager.__enter__()
    timers = writer(outputs, {key: 0.002 for key in outputs})
    status, _ = notify_wait(observer, "0", time.perf_counter_ns() + SLEEP_NS)
    for timer in timers:
        timer.join()
    manager.__exit__(None, None, None)
    expect(status == "notified", "write between read and wait was lost")
    rows.append(dict(name="write-between-read-and-wait", status=status))

    class FakeObserver:
        tails = {11: ("0", None), 12: ("1", None)}
    fake = FakeObserver()
    calls = []
    def failed_select(*_args):
        calls.append("select")
        raise OSError("synthetic observer failure")
    sleeps = []
    status, error = notify_wait(fake, "0", time.perf_counter_ns() + SLEEP_NS,
        select_fn=failed_select, sleep_fn=sleeps.append)
    expect(status == "fallback" and error == "OSError" and len(sleeps) == 1,
           "observer failure did not use the original sleep")
    expect(calls == ["select"], "unexpected repeated failure path")
    rows.append(dict(name="observer-failure-fallback", status=status, sleeps=len(sleeps)))

    calls = []
    def ready_select(_fds, _a, _b, _c):
        calls.append("select")
        return [11]
    status, _ = notify_wait(fake, "0", time.perf_counter_ns() + SLEEP_NS,
        select_fn=ready_select, read_fn=lambda *_args: None)
    incomplete = initial_outputs(root / "no-cache")
    ready, path = stalled299(wait, list(incomplete.values()), 1005, {},
                             lambda path: path.read_bytes())
    expect(status == "notified" and not ready, "notification was cached as readiness")
    rows.append(dict(name="notification-is-not-readiness", status=status, ready=ready))

    def stale_read(*_args):
        raise OSError("synthetic stale descriptor")
    sleeps = []
    status, error = notify_wait(fake, "0", time.perf_counter_ns() + SLEEP_NS,
        select_fn=ready_select, read_fn=stale_read, sleep_fn=sleeps.append)
    expect(status == "fallback" and sleeps, "stale descriptor did not fall back")
    rows.append(dict(name="stale-descriptor-fallback", status=status, error=error))

    outputs = initial_outputs(root / "partial")
    manager = wait.observe(outputs)
    observer = manager.__enter__()
    path = outputs["0"]
    with path.open("ab") as stream:
        stream.write(b"NPROG1 1006 61440 0")
        stream.flush()
    status, _ = notify_wait(observer, "0", time.perf_counter_ns() + SLEEP_NS)
    manager.__exit__(None, None, None)
    expect(status == "notified", "partial-line notification missing")
    ready, next_path = stalled299(wait, list(outputs.values()), 1005, {},
                                  lambda item: item.read_bytes())
    expect(not ready and next_path == outputs["1"], "partial line bypassed remaining ranks")
    rows.append(dict(name="partial-line-uses-full-parser", status=status, ready=ready))

    outputs = initial_outputs(root / "cleanup")
    manager = wait.observe(outputs)
    observer = manager.__enter__()
    fds = tuple(observer.tails)
    manager.__exit__(None, None, None)
    for fd in fds:
        try:
            os.fstat(fd)
        except OSError:
            continue
        raise RuntimeError("observer descriptor leaked")
    rows.append(dict(name="observer-cleanup", passed=True))
    rows.append(full_replay(wait, root / "replay"))
    return rows


def run_suite(bench_path, worker_path, root):
    wait = load_wait(bench_path, worker_path)
    root = Path(root)
    checks = contracts(wait, root / "contracts")
    scenarios = {
        "immediate": {key: 0 for key in map(str, range(4))},
        "before-first-sleep": {key: 0.003 for key in map(str, range(4))},
        "beyond-two-sleeps": {key: 0.012 for key in map(str, range(4))},
        "staggered": {"0": 0.020, "1": 0.002, "2": 0.002, "3": 0.002},
    }
    series = []
    for scenario, delays in scenarios.items():
        trials = []
        variants = ("original", "notify", "poll")
        orders = (variants, tuple(reversed(variants))) * 3
        for order in orders:
            for name in order:
                outputs = initial_outputs(root / scenario / f"{len(trials)}-{name}")
                poll_seconds = 0.001 if name == "poll" else 0.005
                trials.append(timed_trial(wait, name, outputs, delays,
                                          poll_seconds=poll_seconds))
        summary = []
        for name in variants:
            values = [row for row in trials if row["variant"] == name]
            summary.append(dict(
                variant=name,
                wait_ms=sorted(row["wait_ns"] for row in values)[len(values) // 2] / 1e6,
                max_wait_ms=max(row["wait_ns"] for row in values) / 1e6,
                total_ms=sorted(row["total_ns"] for row in values)[len(values) // 2] / 1e6,
                loops=sorted(row["loops"] for row in values)[len(values) // 2],
                reads=sorted(row["reads"] for row in values)[len(values) // 2],
                selects=sorted(row["selects"] for row in values)[len(values) // 2],
                notifications=sorted(row["notifications"] for row in values)[len(values) // 2],
                fallbacks=sorted(row["fallbacks"] for row in values)[len(values) // 2],
                setup_ms=sorted(row["setup_ns"] for row in values)[len(values) // 2] / 1e6,
                cleanup_ms=sorted(row["cleanup_ns"] for row in values)[len(values) // 2] / 1e6,
            ))
        series.append(dict(scenario=scenario, results=summary, trials=trials))
    return dict(schema="wait307.v1", contracts=checks, series=series)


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
