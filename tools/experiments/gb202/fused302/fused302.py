# SPDX-License-Identifier: MIT
"""Fuse record and progress parsing while preserving record/ACK error precedence."""
import __future__
import ast
from copy import deepcopy
import json
from pathlib import Path
from statistics import median
import sys
import time
from types import SimpleNamespace

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "fence289"),
                str(Path(__file__).resolve().parents[1] / "capture292"),
                str(Path(__file__).resolve().parents[1] / "lines298")]
from fence289 import _read_verified, make_case, checkpoint
from capture292 import pad_frames
from lines298 import B57_SHA256, load_lines


def expect(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def _fused_record(raw):
    tree = ast.parse(raw)
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_record_bytes")
    function.name = "_record_bytes_fused"
    loop_index = next(index for index, node in enumerate(function.body)
                      if isinstance(node, ast.For)
                      and isinstance(node.iter, ast.Call)
                      and isinstance(node.iter.func, ast.Attribute)
                      and node.iter.func.attr == "splitlines")
    init = ast.parse("progress_rows = []\nprogress_resumes = {}\nprogress_error = None").body
    function.body[loop_index:loop_index] = init
    loop = next(node for node in function.body if isinstance(node, ast.For)
                and isinstance(node.iter, ast.Call)
                and isinstance(node.iter.func, ast.Attribute)
                and node.iter.func.attr == "splitlines")
    progress_step = ast.parse('''if progress_error is None:
    try:
        if line.startswith(b"NPROG1 "):
            stamp, tiles, duty = map(int, line.split()[1:])
            require(stamp >= 0 and tiles >= 0 and -2 <= duty <= 1000, "invalid progress")
            require(not progress_rows or (stamp > progress_rows[-1][0]
                                          and tiles >= progress_rows[-1][1]),
                    "non-monotonic progress")
            progress_rows.append((stamp, tiles, duty))
        elif line.startswith(b"NRESUME1 "):
            fields = line.split()[1:]
            if len(fields) == 4 and all(v.isdigit() and len(v) <= 19 for v in fields):
                seq, done, admitted, _ = map(int, fields)
                progress_resumes[seq] = (admitted, done)
    except (ValueError, RuntimeError) as error:
        progress_error = error
''').body[0]
    loop.body.insert(0, progress_step)
    for node in ast.walk(function):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
            node.value.elts.extend([ast.Name(id="progress_rows", ctx=ast.Load()),
                                    ast.Name(id="progress_resumes", ctx=ast.Load()),
                                    ast.Name(id="progress_error", ctx=ast.Load())])
    module = ast.Module(body=[function], type_ignores=[])
    return compile(ast.fix_missing_locations(module), "fused302-record", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)


def _fused_audit(raw):
    tree = ast.parse(raw)
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_audit")
    class Fuse(ast.NodeTransformer):
        def visit_Assign(self, node):
            self.generic_visit(node)
            if (isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "_record_bytes"):
                node.value.func.id = "_record_bytes_fused"
                node.targets = [ast.Tuple(elts=[ast.Name(id="events", ctx=ast.Store()),
                    ast.Name(id="snapshots", ctx=ast.Store()),
                    ast.Name(id="samples", ctx=ast.Store()),
                    ast.Name(id="progress_resumes", ctx=ast.Store()),
                    ast.Name(id="progress_error", ctx=ast.Store())], ctx=ast.Store())]
                return node
            if (isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "_progress"):
                return None
            return node

        def visit_For(self, node):
            self.generic_visit(node)
            if (isinstance(node.target, ast.Name) and node.target.id == "frame"
                    and any(isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                            and child.func.id == "_check_hold_ack"
                            for child in ast.walk(node))):
                deferred = ast.If(test=ast.Compare(
                    left=ast.Name(id="progress_error", ctx=ast.Load()), ops=[ast.IsNot()],
                    comparators=[ast.Constant(value=None)]),
                    body=[ast.Raise(exc=ast.Name(id="progress_error", ctx=ast.Load()))],
                    orelse=[])
                return [node, deferred]
            return node
    function = Fuse().visit(function)
    module = ast.Module(body=[function], type_ignores=[])
    return compile(ast.fix_missing_locations(module), "fused302-audit", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)


def load_fused(bench_path, worker_path):
    engine = load_lines(bench_path, worker_path, shared=False)
    package = Path(bench_path).parent
    exec(_fused_record((package / "fleet_drain.py").read_bytes()), engine.scope)
    exec(_fused_audit((package / "bench_resident_loopback.py").read_bytes()), engine.scope)
    return engine


def _outcome(call):
    try:
        return dict(value=call(), error=None)
    except (ValueError, RuntimeError, TypeError, KeyError, IndexError) as error:
        return dict(value=None, error=f"{type(error).__name__}: {error}")


def _original_pair(engine, raw, commands, shutdown, generation, frames):
    result = _outcome(lambda: engine.scope["_record_bytes"](
        raw, commands, shutdown_ns=shutdown, generation=generation))
    if result["error"] is not None:
        return result
    events, snapshots = result["value"]
    for frame in frames:
        seq = frame["sequences"]["0"]
        if not commands[seq][2] and seq in events:
            engine.scope["_check_hold_ack"](frame, "0", events[seq][0], events[seq][-1])
    resumes = {}
    progress = _outcome(lambda: engine.scope["_progress"](raw, resumes))
    return dict(value=progress["value"], record=(events, snapshots),
                resumes=resumes, error=progress["error"])


def _fused_pair(engine, raw, commands, shutdown, generation, frames):
    result = _outcome(lambda: engine.scope["_record_bytes_fused"](
        raw, commands, shutdown_ns=shutdown, generation=generation))
    if result["error"] is not None:
        return result
    events, snapshots, rows, resumes, progress_error = result["value"]
    for frame in frames:
        seq = frame["sequences"]["0"]
        if not commands[seq][2] and seq in events:
            engine.scope["_check_hold_ack"](frame, "0", events[seq][0], events[seq][-1])
    error = None if progress_error is None else f"{type(progress_error).__name__}: {progress_error}"
    return dict(value=None if progress_error is not None else rows,
                record=(events, snapshots), resumes=resumes, error=error)


def differential(original, fused):
    generation = "0" * 32
    commands = {2: (1000, 1003, 0), 3: (1004, 1006, 1000)}
    valid = (f"NDRAIN2 2 1004 1001 1002 1003 1005 61440 {generation}\n"
             "NPROG1 1006 61440 0\n"
             "NRESUME1 3 1100 1050 1003\n"
             "NPROG1 1007 61440 0\n"
             "NPIPE1 CLOSED 1200\n").encode()
    cases = [
        ("valid", valid),
        ("crlf", valid.replace(b"\n", b"\r\n")),
        ("empty", b""),
        ("blank-lines", b"\n\r\n" + valid + b"\n\r\n"),
        ("other-incomplete", b"OTHER"),
        ("incomplete-drain", valid.splitlines(keepends=True)[0][:-1]),
        ("incomplete-pipe", b"NPIPE1 CLOSED 1200"),
        ("tag-inside", b"NOTE NDRAIN2 2 1004 1001 1002 1003 1005 1 x\n"),
        ("bad-generation", valid.replace(generation.encode(), b"1" * 32)),
        ("cr-only", valid.replace(b"\n", b"\r")),
        ("nonmonotonic", valid + b"NPROG1 1005 61440 0\n"),
        ("closed-resume", valid + b"NRESUME1 4 1200 1100 1100\n"),
        ("bad-resume-fields", valid + b"NRESUME1 4 x y z\n"),
        ("incomplete-progress", valid + b"NPROG1 1008 61440 0"),
        ("progress-error-freezes-resumes", valid.replace(b"NPIPE1 CLOSED 1200\n", b"")
         + b"NPROG1 1005 61440 0\nNRESUME1 4 1200 1100 1100\n"),
    ]
    results = []
    for name, raw in cases:
        shutdown = None if name == "incomplete-pipe" else 1200
        case_commands = dict(commands)
        if name == "progress-error-freezes-resumes":
            case_commands[4] = (1007, 1009, 1000)
        old = _outcome(lambda: _original_pair(
            original, raw, case_commands, shutdown, generation, []))
        new = _outcome(lambda: _fused_pair(
            fused, raw, case_commands, shutdown, generation, []))
        same = old == new
        results.append(dict(name=name, same=same, original=old, fused=new))
        expect(same, name)
        if name == "progress-error-freezes-resumes":
            expect(old["value"]["error"] == "RuntimeError: non-monotonic progress",
                   "wrong freeze error")
            expected_resumes = {3: (1050, 1100)}
            expect(old["value"]["resumes"] == expected_resumes, "original resumes changed")
            expect(new["value"]["resumes"] == expected_resumes, "fused resumes changed")
    missing = dict(sequences={"0": 2}, start_ns=1000, end_ns=1003,
                   duty=[0], writes={})
    for name, raw in (("missing-writes-precedes-progress", valid + b"NPROG1 1005 61440 0\n"),):
        old = _outcome(lambda: _original_pair(original, raw, commands, 1200, generation, [missing]))
        new = _outcome(lambda: _fused_pair(fused, raw, commands, 1200, generation, [missing]))
        same = old == new
        results.append(dict(name=name, same=same, original=old, fused=new))
        expect(same, name)
    return results


def integrated_rejections(original, fused, root):
    rows = []
    for name, duplicate in (("integrated-missing-writes", False),
                            ("integrated-record-precedes-progress", True)):
        report, outputs, begin = make_case(Path(root) / name)
        report["frames"][1]["writes"].pop("0")
        path = Path(root) / name / "0" / "output"
        extra = b"NPROG1 1005 61440 0\n"
        if duplicate:
            extra = outputs["0"].splitlines(keepends=True)[0] + extra
        path.write_bytes(path.read_bytes() + extra)
        original_report, fused_report = deepcopy(report), deepcopy(report)
        old = _outcome(lambda: original.full(Path(root) / name, original_report))
        new = _outcome(lambda: fused.full(Path(root) / name, fused_report))
        same = old == new and original_report == fused_report
        rows.append(dict(name=name, same=same, original=old, fused=new,
                         same_state=original_report == fused_report))
        expect(same, name)
    empty = dict(devices=[], panel_mode="compact", rows=1536, cols=5120, K=4096,
                 tile_rows=8, tile_cols=16, frames=[], phases=[],
                 drain_generations={}, observe_drain=False)
    original_empty, fused_empty = deepcopy(empty), deepcopy(empty)
    old = _outcome(lambda: original.full(Path(root) / "empty", original_empty))
    new = _outcome(lambda: fused.full(Path(root) / "empty", fused_empty))
    same = old == new and original_empty == fused_empty
    rows.append(dict(name="empty-devices", same=same, original=old, fused=new,
                     same_state=original_empty == fused_empty))
    expect(same, "empty-devices")
    return rows


def _write_initial(root, outputs):
    for key, raw in outputs.items():
        (Path(root) / key / "output").write_bytes(raw)


def measure_pair(engine, root, template, outputs, begin, tail=None, expected_fast=None):
    report = deepcopy(template)
    _write_initial(root, outputs)
    started = time.perf_counter_ns()
    saved = checkpoint(engine, root, report, begin)
    pause_ns = time.perf_counter_ns() - started
    if tail:
        for key, extra in tail.items():
            path = Path(root) / key / "output"
            path.write_bytes(path.read_bytes() + extra)
    started = time.perf_counter_ns()
    fast = engine.refresh291(Path(root), report, begin, saved, engine.audit)
    still_ns = time.perf_counter_ns() - started
    if expected_fast is not None:
        expect(fast is expected_fast, f"refresh fast={fast}, expected {expected_fast}")
    return report, pause_ns, still_ns, pause_ns + still_ns


def cost_series(bench_path, worker_path, root, rows, padding, tail_kind=None):
    report, outputs, begin = make_case(root, rows=rows, pending=0)
    if padding:
        pad_frames(report, padding, root)
    outputs = {key: (root / key / "output").read_bytes() for key in outputs}
    tail = None
    expected_fast = None
    if tail_kind is not None:
        expected_fast = tail_kind == "fast"
        extra = f"NPROG1 {begin} 61440 0\nNPROG1 {begin + 1} 61440 0\n".encode()
        if tail_kind == "fallback":
            extra = b"NOTE synthetic\n" + extra
        tail = {key: extra for key in outputs}
    engines = dict(original=load_lines(bench_path, worker_path, shared=False),
                   fused=load_fused(bench_path, worker_path))
    totals = {name: [] for name in engines}
    pauses = {name: [] for name in engines}
    stills = {name: [] for name in engines}
    orders = (("original", "fused"), ("fused", "original")) * 3
    for order in orders:
        reports = {}
        for name in order:
            candidate, pause, still, total = measure_pair(
                engines[name], root, report, outputs, begin, tail, expected_fast)
            reports[name] = candidate
            totals[name].append(total)
            pauses[name].append(pause)
            stills[name].append(still)
        expect(reports["original"] == reports["fused"], "final report mismatch")
    return dict(rows_per_rank=rows, extra_frames=padding, tail=tail_kind,
                original_ms=median(totals["original"]) / 1e6,
                fused_ms=median(totals["fused"]) / 1e6,
                original_pause_ms=median(pauses["original"]) / 1e6,
                fused_pause_ms=median(pauses["fused"]) / 1e6,
                original_still_ms=median(stills["original"]) / 1e6,
                fused_still_ms=median(stills["fused"]) / 1e6,
                ratio=median(totals["original"]) / median(totals["fused"]))


def run_suite(bench_path, worker_path, root):
    root = Path(root)
    original = load_lines(bench_path, worker_path, shared=False)
    fused = load_fused(bench_path, worker_path)
    cases = differential(original, fused)
    integrated = integrated_rejections(original, fused, root / "integrated")
    series = []
    for rows, padding, tail_kind in ((100, 0, None), (1000, 0, None), (5000, 0, None),
                                     (100, 1000, None), (100, 5000, None),
                                     (1460, 1266, "fast"), (1460, 1266, "fallback")):
        series.append(cost_series(bench_path, worker_path,
                                  root / f"case-{rows}-{padding}-{tail_kind}",
                                  rows, padding, tail_kind))
    return dict(schema="fused302.v1", differential=cases,
                integrated=integrated, series=series)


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
