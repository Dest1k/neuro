# SPDX-License-Identifier: MIT
"""Compare the existing resume extension with full pause/still replay on CPU."""
import __future__
import ast
from copy import deepcopy
from dataclasses import dataclass, fields
from hashlib import sha256
import json
import marshal
from pathlib import Path
import re
from statistics import median
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

BENCH_SHA256 = "6f50fc9b8031e70de66c74c7fe3fe41d3f00ad76ed3f44eb7c562149db05df53"
WORKER_SHA256 = "6bac7c87f67f6b24a6e9922fa8688b46b567df898b833bad015a8e1f3123ed97"
HELPER_SHA256 = {
    "fleet_drain.py": "baf05abf01b79a11467499499ac00e3b00f1c4e73330cf90f93500850f483592",
    "drain_observation.py": "b4b47c3a2f13e5c1c0cb1db17a3972a15dc09d8ac23d18e52ff714933f9c6fc5",
    "verify_fleet_window.py": "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605",
    "fleet_geometry.py": "5aa76156220e44c32d3f38c5f189dd499a0f04fa07477bfabe4ce3d158f433c3",
    "bench_fleet_window.py": "bef8fac04af0de472bc1e3bd27160554913a3b7d00da20a1109c3c387e463296",
}
GRID = 61440


def _read_verified(path, expected):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"source mismatch: {path}")
    return raw


def _exec(raw, names, scope, *, assignments=()):
    tree = ast.parse(raw)
    nodes = []
    for name in assignments:
        nodes.append(next(node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == name
                                  for target in node.targets)))
    for name in names:
        nodes.append(next(node for node in tree.body
                          if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                          and node.name == name))
    module = ast.Module(body=nodes, type_ignores=[])
    code = compile(module, "fence289-source", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)
    exec(code, scope)


def load_engine(bench_path, worker_path, worker_digest=WORKER_SHA256):
    bench_raw = _read_verified(bench_path, BENCH_SHA256)
    worker_raw = _read_verified(worker_path, worker_digest)
    package = Path(bench_path).parent
    scope = dict(marshal=marshal, re=re, hashlib=__import__("hashlib"), __package__="")
    _exec(_read_verified(package / "bench_fleet_window.py",
                         HELPER_SHA256["bench_fleet_window.py"]), ("require",), scope)
    _exec(_read_verified(package / "fleet_drain.py", HELPER_SHA256["fleet_drain.py"]),
          ("_check", "_ns", "_read_output", "_record_bytes", "_commands"), scope)
    _exec(_read_verified(package / "verify_fleet_window.py",
                         HELPER_SHA256["verify_fleet_window.py"]), ("_progress",), scope)
    _exec(_read_verified(package / "drain_observation.py",
                         HELPER_SHA256["drain_observation.py"]), ("checked_read",), scope)
    geometry = dict(dataclass=dataclass, fields=fields)
    _exec(_read_verified(package / "fleet_geometry.py", HELPER_SHA256["fleet_geometry.py"]),
          ("FleetGeometry",), geometry, assignments=("_PANELS",))
    scope["FleetGeometry"] = geometry["FleetGeometry"]
    _exec(bench_raw, ("_check_hold_ack", "_audit"), scope)
    scope["_NIF1_TTL_NS"] = 350_000_000
    _exec(worker_raw, ("frozen", "extend"), scope)

    def full(root, report, through_ns=None, capture=None):
        observation = SimpleNamespace(checked_read=scope["checked_read"])
        with patch.dict(sys.modules, {"drain_observation": observation}):
            return scope["_audit"](root, report, through_ns=through_ns, capture=capture)

    audit = SimpleNamespace(FleetGeometry=scope["FleetGeometry"],
                            _read_output=scope["_read_output"],
                            _progress=scope["_progress"], _audit=full)
    return SimpleNamespace(scope=scope, full=full, audit=audit,
                           extend=scope["extend"], frozen=scope["frozen"])


def _frame(sequences, start, end, duty, epoch, reason, writes=False):
    return dict(sequences={str(rank): sequences for rank in range(4)},
                start_ns=start, end_ns=end, duty=[duty] * 4, epoch=epoch, reason=reason,
                writes={str(rank): [start + 1, start + 2] for rank in range(4)}
                if writes else {})


def make_case(root, rows=6, pending=2):
    if rows < 6 or rows - pending < 3 or pending < 0:
        raise ValueError("invalid fixture size")
    root = Path(root)
    generations = {str(rank): f"{rank:032x}" for rank in range(4)}
    frames = [_frame(1, 500, 501, 1000, 0, "warmup"),
              _frame(2, 1000, 1003, 0, 1, "request", writes=True)]
    reads = {}
    outputs = {}
    end = 1005 + rows
    for rank in range(4):
        key = str(rank)
        generation = generations[key]
        drain = (f"NDRAIN2 2 1004 1001 1002 1003 1005 {GRID} {generation}\n").encode()
        lines = [drain, b"NPROG1 1 0 0\n"]
        lines.extend(f"NPROG1 {1006 + index} {GRID} 0\n".encode()
                     for index in range(rows))
        raw = b"".join(lines)
        outputs[key] = raw
        reads[key] = dict(end_offset=len(drain), read_ns=1007,
                          line_sha256=sha256(drain).hexdigest())
        directory = root / key
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "output").write_bytes(raw)
    phase = dict(name="warm_hold", workers={}, frame=1, request_in_ns=999,
                 epoch=1, reads=reads, last_ns=end - pending)
    report = dict(devices=list(range(4)), panel_mode="compact", rows=1536, cols=5120,
                  K=4096, tile_rows=8, tile_cols=16, frames=frames, phases=[phase],
                  drain_generations=generations, observe_drain=True,
                  second=dict(frame=1, reads=reads, request_in_ns=999, epoch=2, bridge=[]))
    return report, outputs, end + 1


def checkpoint(engine, root, report, through_ns):
    report["phases"][-1]["last_ns"] = through_ns
    captured = {}
    engine.full(Path(root), report, through_ns=through_ns, capture=captured)
    return engine.frozen(report), captured


def replay(engine, root, report, begin):
    report["phases"][-1]["last_ns"] = begin
    return engine.full(Path(root), report)


def fast_still(engine, root, report, saved, begin, observed=None):
    used_full = [False]

    def fallback(root, report, through_ns=None, capture=None):
        used_full[0] = True
        if through_ns is not None:
            report["phases"][-1]["last_ns"] = through_ns
        return engine.full(root, report, through_ns=through_ns, capture=capture)

    audit = SimpleNamespace(FleetGeometry=engine.audit.FleetGeometry,
                            _read_output=engine.audit._read_output,
                            _progress=engine.audit._progress, _audit=fallback)
    try:
        engine.extend(Path(root), report, begin, saved, audit)
    finally:
        report["phases"][-1]["last_ns"] = begin
        if observed is not None:
            observed[0] = "full" if used_full[0] else "fast"
    return "full" if used_full[0] else "fast"


def outcome(call):
    try:
        call()
        return None
    except (ValueError, RuntimeError, KeyError, IndexError) as error:
        return f"{type(error).__name__}: {error}"


def _write_outputs(root, outputs, tail=b"", changed_prefix=False):
    for key, raw in outputs.items():
        directory = Path(root) / key
        directory.mkdir(parents=True, exist_ok=True)
        if changed_prefix:
            raw = b"X" + raw[1:]
        (directory / "output").write_bytes(raw + tail)


def run_suite(engine, root, sizes=(100, 1000, 5000)):
    root = Path(root)
    base_report, base_outputs, begin = make_case(root / "base")
    saved = checkpoint(engine, root / "base", base_report, begin - 3)
    scenarios = []

    def evaluate(name, *, tail=b"", changed_prefix=False, report_change=None,
                 direct=True, expected_mode=None, final_replay=False):
        full_report, fast_report = deepcopy(base_report), deepcopy(base_report)
        if report_change is not None:
            report_change(full_report)
            report_change(fast_report)
        full_root, fast_root = root / (name + "-full"), root / (name + "-fast")
        for target in (full_root, fast_root):
            _write_outputs(target, base_outputs, tail, changed_prefix)
        full_error = outcome(lambda: replay(engine, full_root, full_report, begin)) if direct else None
        mode = [None]
        fast_error = outcome(lambda: mode.__setitem__(0, fast_still(
            engine, fast_root, fast_report, deepcopy(saved), begin, observed=mode)))
        same_state = full_report == fast_report
        replay_ok = None
        if final_replay and full_error is None and fast_error is None:
            replayed = deepcopy(fast_report)
            replay_ok = outcome(lambda: replay(engine, fast_root, replayed, begin)) is None
            replay_ok = replay_ok and replayed == full_report
        scenarios.append(dict(name=name, direct=direct, full_error=full_error,
                              fast_error=fast_error, mode=mode[0], same_state=same_state,
                              final_replay=replay_ok))
        if expected_mode is not None:
            assert mode[0] == expected_mode, (name, mode[0])
        if direct and expected_mode is not None:
            assert full_error == fast_error, (name, full_error, fast_error)
            assert same_state, name
        else:
            assert fast_error is not None, name

    evaluate("already-read-pending", expected_mode="fast", final_replay=True)
    held = f"NPROG1 {begin} {GRID} 0\n".encode()
    evaluate("new-held-tail", tail=held, expected_mode="fast", final_replay=True)
    evaluate("mixed-records-use-full", tail=b"NOTE synthetic\n" + held,
             expected_mode="full", final_replay=True)
    duplicate = (f"NDRAIN2 2 1004 1001 1002 1003 1005 {GRID} "
                 f"{base_report['drain_generations']['0']}\n").encode()
    evaluate("late-ack-rejected", tail=duplicate, expected_mode="full")
    evaluate("nonmonotonic-tail-rejected", tail=b"NPROG1 1008 61440 0\n",
             expected_mode=None, direct=False)
    evaluate("changed-prefix-rejected", changed_prefix=True, direct=False)

    def phase_change(report):
        report["phases"][-1]["name"] = "resume"
    evaluate("phase-boundary-rejected", report_change=phase_change, direct=False)

    def epoch_change(report):
        report["second"]["epoch"] += 1
    evaluate("second-epoch-rejected", report_change=epoch_change, direct=False)

    def worker_change(report):
        report["phases"][-1]["workers"]["0"]["last_tiles"] += GRID
    evaluate("worker-state-rejected", report_change=worker_change, direct=False)

    benchmark = []
    for rows in sizes:
        report, outputs, end = make_case(root / f"bench-{rows}", rows=rows, pending=0)
        saved = checkpoint(engine, root / f"bench-{rows}", report, end)
        full_times, fast_times = [], []
        for _ in range(3):
            candidate = deepcopy(report)
            started = time.perf_counter_ns()
            replay(engine, root / f"bench-{rows}", candidate, end)
            full_times.append(time.perf_counter_ns() - started)
            candidate = deepcopy(report)
            started = time.perf_counter_ns()
            assert fast_still(engine, root / f"bench-{rows}", candidate,
                              deepcopy(saved), end) == "fast"
            fast_times.append(time.perf_counter_ns() - started)
            assert candidate == deepcopy(report)
        benchmark.append(dict(rows_per_rank=rows, bytes_per_rank=len(outputs["0"]),
                              full_ms=median(full_times) / 1e6,
                              fast_ms=median(fast_times) / 1e6,
                              ratio=median(full_times) / median(fast_times)))
    return dict(schema="fence289.v1", scenarios=scenarios, benchmark=benchmark)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    engine = load_engine(args.bench, args.worker)
    print(json.dumps(run_suite(engine, args.root), sort_keys=True))


if __name__ == "__main__":
    main()
