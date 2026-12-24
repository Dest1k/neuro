# SPDX-License-Identifier: MIT
"""Compare original and shared line parsing on possible B57/B58 HOLD cuts.

Run in a fresh Python process against the offline research checkout. No
operator modules, model, network or GPU calls. Only aggregate timings leave
this process. Both variants read the same in-memory prefixes.
"""
from copy import deepcopy
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

if __package__:
    from .test_delta291 import RANKS, pinned, prefix
else:
    from test_delta291 import RANKS, pinned, prefix


RESEARCH = {
    "fence289": "f9b13558cc785fdbc93a3f6b9d79afd501ce4555ad34456bf6b051308cdbf89f",
    "capture292": "4d576d6a492d6082b743395b3eda47c20cf8f04b16563994d7934afa652b3c6c",
    "lines298": "f894321b23684a3804fba070f5c3ba877a0159f05cff6add27f35f0f1c79da9f",
}
REPORTS = {
    "B57": "aee39daf20f8e88154df601cab93d9c4999ea0c290ba928e0657dfa277a02d78",
    "B58": "7351e70eacc8d013303f6ef25177b71412350ab58ac8a88db4c12c02527f64a9",
}


def engines(research, package, worker, tmp):
    if any(name in sys.modules for name in RESEARCH):
        raise RuntimeError("fresh interpreter required")
    for name, digest in RESEARCH.items():
        dest = tmp / name / (name + ".py")
        dest.parent.mkdir()
        dest.write_bytes(pinned(research / name / dest.name, digest))
    sys.path.insert(0, str(tmp / "lines298"))
    import lines298
    import fence289

    pins = dict(fence289.HELPER_SHA256, **{"bench_resident_loopback.py": fence289.BENCH_SHA256})
    for name, digest in pins.items():
        (tmp / name).write_bytes(pinned(package / name, digest))
    return [lines298.load_lines(tmp / "bench_resident_loopback.py", worker, shared=shared)
            for shared in (False, True)]


def cut(data, raw, row, late):
    """Truncate only at observed line boundaries. Never synthesize progress."""
    end = row["pause"][7]
    keys = ("K", "cols", "rows", "tile_rows", "tile_cols", "panel_mode",
            "devices", "drain_generations", "observe_drain", "bridge")
    report = {key: data[key] for key in keys}
    report.update(frames=[f for f in data["frames"] if f["end_ns"] <= end],
                  phases=deepcopy(data["phases"][:3]), deliveries=[])
    if row["epoch"] == 2:
        report["second"] = {k: v for k, v in data["second"].items() if not k.startswith("handoff_")}
        for key in ("handoff_perf_ns", "handoff_boot_ns"):
            report[key] = data[key]
    for phase in report["phases"]:
        phase["workers"] = {}
    report["phases"][-1].pop("request_end_ns")
    report["phases"][-1]["last_ns"] = end
    first = {k: prefix(v, row["pause"][7 + late]) for k, v in raw.items()}
    last = {k: prefix(v, row["still"][4 + late]) for k, v in raw.items()}
    return report, first, last, row["still"][4]


def measure(engine, root, template, first, last, now):
    report, captured = deepcopy(template), {}
    buffers = first

    def read(path):
        key = path.parent.name
        if path != root / key / "output":
            raise ValueError("unexpected path")
        return buffers[key]

    engine.audit._read_output = engine.scope["_read_output"] = read
    start = perf_counter_ns()
    engine.full(root, report, capture=captured)
    seal = engine.frozen(report)
    pause = perf_counter_ns() - start
    buffers = last
    start = perf_counter_ns()
    fast = engine.refresh291(root, report, now, (seal, captured), engine.audit)
    still = perf_counter_ns() - start
    if fast is not True or set(captured) != set(RANKS):
        raise ValueError("expected four checked prefixes and fast refresh")
    return (report, seal, captured), (pause, still, pause + still)


def compare(pair, root, sample, pairs=24):
    if pairs < 2 or pairs % 2:
        raise ValueError("balanced order required")
    times = [[], []]
    for i in range(pairs + 4):
        results = {}
        for j in ((0, 1) if i % 2 == 0 else (1, 0)):
            results[j], elapsed = measure(pair[j], root, *sample)
            if i >= 4:
                times[j].append(elapsed)
        if results[0] != results[1]:
            raise ValueError("reports, sealed bytes or captured prefixes differ")
    base, shared = times
    delta = [a[2] - b[2] for a, b in zip(base, shared, strict=True)]
    return dict(pairs=pairs, shared_wins=sum(d > 0 for d in delta),
                original_ns=[median(col) for col in zip(*base)],
                shared_ns=[median(col) for col in zip(*shared)],
                median_saved_ns=median(delta),
                by_order_ns=[median(delta[j::2]) for j in (0, 1)],
                added_bytes=sum(len(sample[2][k])-len(sample[1][k]) for k in RANKS))


def main(research, package, b57, b58):
    if not __debug__:
        raise RuntimeError("checks must be enabled")
    with TemporaryDirectory() as work:
        pair = engines(research, package, b57 / "release/worker25.py", Path(work))
        for name, path in (("B57", b57), ("B58", b58)):
            root = path / "worker-preserved"
            data = json.loads(pinned(root / "result.json", REPORTS[name]))
            raw = {k: pinned(root / k / "output", data["output_sha256"][k]) for k in RANKS}
            for row in data["probe288"]["fences"]:
                for late in (0, 1):
                    sample = cut(data, raw, row, late)
                    result = compare(pair, root, sample)
                    print(json.dumps(dict(run=name, epoch=row["epoch"], late=late, **result)))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
