# SPDX-License-Identifier: MIT
"""Offline review of FUSED302 using the two possible HOLD cuts per body.

All comparisons run on the same buffers. Only a separate, explicitly synthetic
case appends a harmless marker to force a full second audit. No device I/O.
"""
from copy import deepcopy
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

if __package__:
    from . import replay_lines298 as cuts
else:
    import replay_lines298 as cuts


SOURCES = {**cuts.RESEARCH, "fused302": "8c4fdb80d52747e9355b08a76d032fa1fa34fd34d9072b3c793f08349ac1fb8e"}


def engines(research, package, worker, tmp):
    if not __debug__ or any(name in sys.modules for name in SOURCES):
        raise RuntimeError("fresh interpreter with checks required")
    for name, digest in SOURCES.items():
        dest = tmp / name / (name + ".py")
        dest.parent.mkdir()
        dest.write_bytes(cuts.pinned(research / name / dest.name, digest))
    sys.path.insert(0, str(tmp / "fused302"))
    import fused302
    import fence289

    pins = dict(fence289.HELPER_SHA256, **{"bench_resident_loopback.py": fence289.BENCH_SHA256})
    raw = {name: cuts.pinned(package / name, digest) for name, digest in pins.items()}
    for name, buf in raw.items():
        (tmp / name).write_bytes(buf)
    (tmp / "worker25.py").write_bytes(cuts.pinned(worker, fused302.B57_SHA256))
    pair = [fused302.load_lines(tmp / "bench_resident_loopback.py", tmp / "worker25.py", shared=False)
            for _ in range(2)]
    # Compile directly from the verified bytes, with no second read for the AST.
    scope = pair[1].scope
    exec(fused302._fused_record(raw["fleet_drain.py"]), scope)
    exec(fused302._fused_audit(raw["bench_resident_loopback.py"]), scope)
    return pair


def samples(b57, b58):
    for name, path in (("B57", b57), ("B58", b58)):
        root = path / "worker-preserved"
        data = json.loads(cuts.pinned(root / "result.json", cuts.REPORTS[name]))
        raw = {k: cuts.pinned(root / k / "output", data["output_sha256"][k]) for k in cuts.RANKS}
        for row in data["probe288"]["fences"]:
            for late in (False, True):
                yield name, row["epoch"], late, root, cuts.cut(data, raw, row, late)


def measure(engine, root, sample, fallback):
    template, first, last, now = sample
    report, saved, checked = deepcopy(template), {}, []
    end = report["phases"][-1]["last_ns"]
    if now <= end:
        raise ValueError("unadvanced HOLD")
    buffers = first
    if fallback:
        last = dict(last)
        last["3"] += b"NOTE offline\n"

    def read(path):
        key = path.parent.name
        if key not in cuts.RANKS or path != root / key / "output":
            raise ValueError("unexpected path")
        return buffers[key]

    def full(*args, **kwargs):
        checked.append(kwargs["capture"])
        return engine.full(*args, **kwargs)

    previous = engine.audit._read_output, engine.scope["_read_output"], engine.audit._audit
    engine.audit._read_output = engine.scope["_read_output"] = read
    engine.audit._audit = full
    try:
        start = perf_counter_ns()
        engine.full(root, report, capture=saved)
        seal = engine.frozen(report)
        pause = perf_counter_ns() - start
        buffers = last
        start = perf_counter_ns()
        fast = engine.refresh291(root, report, now, (seal, saved), engine.audit)
        still = perf_counter_ns() - start
    finally:
        engine.audit._read_output, engine.scope["_read_output"], engine.audit._audit = previous
    if (fast is not (not fallback) or len(checked) != int(fallback)
            or report["phases"][-1]["last_ns"] != now):
        raise ValueError("unexpected audit path")
    for captured, inputs in [(saved, first)] + [(c, last) for c in checked]:
        if set(captured) != set(cuts.RANKS) or any(captured[k][0] != inputs[k] for k in cuts.RANKS):
            raise ValueError("wrong prefix")
    return (report, engine.frozen(report), seal, saved, checked), [pause, still]


def summarize(runs):
    if not runs or len(runs) % 2:
        raise ValueError("require balanced AB/BA")
    def medians(index):
        values = [row[index] for row in runs]
        return [median(column) for column in zip(*values, strict=True)] + [median(map(sum, values))]
    delta = [sum(a) - sum(b) for a, b in runs]
    return dict(original_ns=medians(0), fused_ns=medians(1), paired_ns=median(delta),
                by_order_ns=[median(delta[i::2]) for i in (0, 1)],
                wins=sum(d > 0 for d in delta))


def compare(pair, root, sample, fallback, count=16):
    runs = []
    for i in range(count + 4):
        results, times = [None, None], [None, None]
        for j in ((1, 0) if i % 2 else (0, 1)):
            results[j], times[j] = measure(pair[j], root, sample, fallback)
        if results[0] != results[1]:
            raise ValueError("different report, seal or captured evidence")
        if i >= 4:
            runs.append(times)
    return dict(fallback=fallback, runs_ns=runs, **summarize(runs))


def main(research, package, b57, b58):
    with TemporaryDirectory() as work:
        pair = engines(research, package, b57 / "release/worker25.py", Path(work))
        for name, epoch, late, root, sample in samples(b57, b58):
            for fallback in (False, True):
                row = compare(pair, root, sample, fallback)
                print(json.dumps(dict(run=name, epoch=epoch, late=late, **row)), flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
