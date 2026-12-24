# SPDX-License-Identifier: MIT
"""Differential shared-line parsing and alternating full pause/still measurements."""
import __future__
import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
import time
from types import SimpleNamespace

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "fence289"),
                str(Path(__file__).resolve().parents[1] / "capture292")]
from fence289 import _exec, _read_verified, load_engine, make_case, checkpoint
from capture292 import pad_frames

B57_SHA256 = "41d1e7253038b886e896ce9ee909266831f73ced445c986e3b265bf16e528d0a"


def _without_eol(line):
    if line.endswith(b"\r\n"):
        return line[:-2]
    if line.endswith(b"\n") or line.endswith(b"\r"):
        return line[:-1]
    return line


def split_shared(output):
    kept = output.splitlines(keepends=True)
    return kept, [_without_eol(line) for line in kept]


def _optional_lines(raw, name, shared_name):
    tree = ast.parse(raw)
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == name)
    original = next(node for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "output"
                    and node.func.attr == "splitlines")
    replacement = ast.IfExp(
        test=ast.Compare(left=ast.Name(id=shared_name, ctx=ast.Load()),
                         ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]),
        body=ast.Name(id=shared_name, ctx=ast.Load()), orelse=original)
    for node in ast.walk(function):
        if node is original:
            return_node = replacement
            break
    else:
        raise ValueError("missing splitlines")
    class Replace(ast.NodeTransformer):
        def visit_Call(self, node):
            self.generic_visit(node)
            return return_node if node is original else node
    function = Replace().visit(function)
    function.args.kwonlyargs.append(ast.arg(arg=shared_name))
    function.args.kw_defaults.append(ast.Constant(value=None))
    module = ast.Module(body=[function], type_ignores=[])
    return compile(ast.fix_missing_locations(module), "lines298-source", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)


def _shared_audit(raw):
    tree = ast.parse(raw)
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_audit")
    class Extend(ast.NodeTransformer):
        def visit_Assign(self, node):
            self.generic_visit(node)
            if (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "output"):
                shared = ast.Assign(targets=[ast.Name(id="shared_keepends", ctx=ast.Store())],
                    value=ast.Call(func=ast.Attribute(
                        value=ast.Name(id="output", ctx=ast.Load()), attr="splitlines",
                        ctx=ast.Load()), args=[], keywords=[ast.keyword(
                            arg="keepends", value=ast.Constant(value=True))]))
                return [node, shared]
            return node

        def visit_Call(self, node):
            self.generic_visit(node)
            if isinstance(node.func, ast.Name) and node.func.id in ("_record_bytes", "_progress"):
                shared = "shared_keepends"
                node.keywords.append(ast.keyword(arg=shared,
                    value=ast.Name(id=shared, ctx=ast.Load())))
            return node
    function = Extend().visit(function)
    module = ast.Module(body=[function], type_ignores=[])
    return compile(ast.fix_missing_locations(module), "lines298-audit", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)


def load_lines(bench_path, worker_path, shared=False):
    engine = load_engine(bench_path, worker_path, worker_digest=B57_SHA256)
    engine.scope["SimpleNamespace"] = SimpleNamespace
    _exec(_read_verified(worker_path, B57_SHA256), ("refresh291",), engine.scope)
    engine.refresh291 = engine.scope["refresh291"]
    if shared:
        package = Path(bench_path).parent
        scope = engine.scope
        exec(_optional_lines((package / "fleet_drain.py").read_bytes(),
                             "_record_bytes", "shared_keepends"), scope)
        exec(_optional_lines((package / "verify_fleet_window.py").read_bytes(),
                             "_progress", "shared_keepends"), scope)
        exec(_shared_audit((package / "bench_resident_loopback.py").read_bytes()), scope)
        engine.audit._progress = scope["_progress"]
    return engine


def outcome(call):
    try:
        return dict(value=call(), error=None)
    except (ValueError, RuntimeError, TypeError, KeyError, IndexError) as error:
        return dict(value=None, error=f"{type(error).__name__}: {error}")


def _case_report(call):
    result = outcome(call)
    return dict(error=result["error"], value=result["value"])


def differential_cases(original, shared):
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
    ]
    rows = []
    for name, raw in cases:
        shutdown = None if name == "incomplete-pipe" else 1200
        old_record = _case_report(lambda: original.scope["_record_bytes"](
            raw, commands, shutdown_ns=shutdown, generation=generation))
        kept, plain = split_shared(raw)
        assert plain == raw.splitlines()
        new_record = _case_report(lambda: shared.scope["_record_bytes"](
            raw, commands, shutdown_ns=shutdown, generation=generation,
            shared_keepends=kept))
        old_resumes, new_resumes = {}, {}
        old_progress = _case_report(lambda: original.scope["_progress"](raw, old_resumes))
        new_progress = _case_report(lambda: shared.scope["_progress"](
            raw, new_resumes, shared_keepends=kept))
        same = (old_record == new_record and old_progress == new_progress
                and old_resumes == new_resumes)
        rows.append(dict(name=name, same=same, old_record=old_record,
                         new_record=new_record, old_progress=old_progress,
                         new_progress=new_progress,
                         old_resumes=old_resumes, new_resumes=new_resumes))
        assert same, name
    return rows


def measure_pair(engine, root, template, begin):
    report = deepcopy(template)
    started = time.perf_counter_ns()
    saved = checkpoint(engine, root, report, begin)
    pause_ns = time.perf_counter_ns() - started
    started = time.perf_counter_ns()
    assert engine.refresh291(Path(root), report, begin, saved, engine.audit) is True
    still_ns = time.perf_counter_ns() - started
    return report, pause_ns, still_ns, pause_ns + still_ns


def cost_series(bench_path, worker_path, root, rows, padding):
    report, outputs, begin = make_case(root, rows=rows, pending=0)
    if padding:
        pad_frames(report, padding, root)
    original = load_lines(bench_path, worker_path, shared=False)
    shared = load_lines(bench_path, worker_path, shared=True)
    engines = dict(original=original, shared=shared)
    totals = {name: [] for name in engines}
    pauses = {name: [] for name in engines}
    stills = {name: [] for name in engines}
    orders = (("original", "shared"), ("shared", "original")) * 3
    for order in orders:
        reports = {}
        for name in order:
            candidate, pause, still, total = measure_pair(
                engines[name], root, report, begin)
            reports[name] = candidate
            totals[name].append(total)
            pauses[name].append(pause)
            stills[name].append(still)
        assert reports["original"] == reports["shared"]
    return dict(rows_per_rank=rows, extra_frames=padding,
                bytes_per_rank=(root / "0" / "output").stat().st_size,
                original_ms=median(totals["original"]) / 1e6,
                shared_ms=median(totals["shared"]) / 1e6,
                original_pause_ms=median(pauses["original"]) / 1e6,
                shared_pause_ms=median(pauses["shared"]) / 1e6,
                original_still_ms=median(stills["original"]) / 1e6,
                shared_still_ms=median(stills["shared"]) / 1e6,
                ratio=median(totals["original"]) / median(totals["shared"]))


def run_suite(bench_path, worker_path, root):
    root = Path(root)
    original = load_lines(bench_path, worker_path, shared=False)
    shared = load_lines(bench_path, worker_path, shared=True)
    differential = differential_cases(original, shared)
    series = []
    for rows, padding in ((100, 0), (1000, 0), (5000, 0),
                          (100, 1000), (100, 5000)):
        series.append(cost_series(bench_path, worker_path,
                                  root / f"case-{rows}-{padding}", rows, padding))
    return dict(schema="lines298.v1", differential=differential, series=series)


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
