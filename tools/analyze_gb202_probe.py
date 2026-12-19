#!/usr/bin/env python3
"""Check a complete gb202_probe JSONL stream for the preselected shape(s).

The default requires all five panels. A separately launched single panel
must be selected explicitly, with its own fingerprints and mirror order.
Do not infer a baseline from a different run, or salvage partial streams.

Each pair has two mirrored visits per shape and variant. Pool their event
times for equal work before computing ratios within that pair. The summary
describes kernel arithmetic on resident operands. mma_final_xor still writes
the last XOR, so the time delta includes any change in compiler scheduling.
With --ptxas-pair (O3 vs O1) or --stripe-pair (stripe2 vs stripe3) both
kernels write the full transcript. The second kernel's speedup in percent
is 100 * (time_first / time_second - 1) within each mirrored pair.
Device identity, process exit and external test conditions need separate checks.
The device record selects one sample clock for the entire stream. Untagged
archives use Unix nanoseconds. Linux CLOCK_MONOTONIC stamps are local to the
same boot and time namespace. CUDA event durations drive all comparisons.
"""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import median


# CPU sample fingerprints, in the producer's fixed --shape all order.
CASES = (
    (1536, 5120, 0x21C29048),
    (1536, 5888, 0x87D9D309),
    (1536, 6016, 0x244A3FB5),
    (1536, 6144, 0x64705143),
    (3072, 6016, 0xDB0A1A53),
)
SHAPES = {f"{m}x{n}": (m, n, fingerprint) for m, n, fingerprint in CASES}
FULL, LAST = "transcript", "mma_final_xor"
PTXAS = ("ptxas_o3", "ptxas_o1")
STRIPE = ("stripe2", "stripe3")
K = 4096


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _object(items):
    obj = dict(items)
    _require(len(obj) == len(items), "duplicate JSON key")
    return obj


def _read(stream, expected, *fields, optional=()):
    line = stream.readline(4097)
    _require(len(line) <= 4096 and line.endswith(b"\n"), "missing or incomplete record")
    row = json.loads(line.decode("utf-8"), object_pairs_hook=_object)
    _require(isinstance(row, dict) and row.keys() - set(optional) == expected.keys() | set(fields),
             "unexpected record or fields")
    for key, value in expected.items():
        _require(type(row[key]) is type(value) and row[key] == value, f"invalid {expected['type']} {key}")
    return row


def _integer(value, lo=1, hi=2**31 - 1):
    _require(type(value) is int and lo <= value <= hi, "invalid integer")


def _positive(value):
    _require(type(value) in (float, int) and 0 < value < math.inf, "invalid measurement")
    return float(value)


def _device(stream, sms, variants):
    device = _read(stream, dict(type="device", sm_count=sms),
                   "ordinal", "name", "pci_bus_id", "cuda_driver_api", "cuda_runtime",
                   optional=("sample_clock",))
    bounds = ("start_unix_ns", "end_unix_ns")
    if "sample_clock" in device:
        _require(device["sample_clock"] == "CLOCK_MONOTONIC", "unknown sample clock")
        bounds = ("start_monotonic_ns", "end_monotonic_ns")
    _integer(device["ordinal"], 0, 65535)
    _integer(device["cuda_driver_api"])
    _integer(device["cuda_runtime"])
    _require(isinstance(device["name"], str) and device["name"].strip(), "missing device name")
    pci = device["pci_bus_id"]
    _require(isinstance(pci, str) and re.fullmatch(r"[a-fA-F0-9]{4,8}:[a-fA-F0-9]{2}:[a-fA-F0-9]{2}\.[0-7]", pci),
             "invalid PCI address")
    kernels = {}
    for variant in variants:
        row = _read(stream, dict(type="kernel", variant=variant, binary_version=120, threads_per_cta=128),
                    "num_regs", "shared_bytes", "local_bytes", "ptx_version", "max_cta_per_sm", "capacity_ctas")
        _integer(row["num_regs"], 1, 255)
        _integer(row["shared_bytes"])
        _integer(row["local_bytes"], 0)
        _integer(row["ptx_version"], 0)
        _integer(row["max_cta_per_sm"], 1, 12)  # SM120, 128 threads per CTA
        _integer(row["capacity_ctas"])
        _require(row["capacity_ctas"] == row["max_cta_per_sm"] * sms, "inconsistent capacity")
        kernels[variant] = {k: v for k, v in row.items() if k not in ("type", "variant")}
    return kernels, bounds


def _spread(values):
    center = median(values)
    return dict(median=center, mad=median(abs(x - center) for x in values),
                min=min(values), max=max(values))


def _comparison(ptxas_pair, stripe_pair):
    _require(not (ptxas_pair and stripe_pair), "choose only one paired experiment")
    if stripe_pair:
        return STRIPE, "stripe3_speedup_vs_stripe2_pct"
    if ptxas_pair:
        return PTXAS, "ptxas_o1_speedup_vs_o3_pct"
    return (FULL, LAST), "transcript_time_overhead_pct"


def analyze(stream, *, pairs, reps, sms, ptxas_pair=False, stripe_pair=False, shape="all"):
    """Read binary JSONL. Reject partial runs and any deviation from the planned visit order."""
    (first, second), _ = _comparison(ptxas_pair, stripe_pair)
    _integer(pairs, 1, 128)
    _integer(reps, 1, 32)
    _integer(sms)
    _require(isinstance(shape, str) and (shape == "all" or shape in SHAPES), "unknown shape")
    selected = CASES if shape == "all" else (SHAPES[shape],)
    panels = []
    for m, n, fingerprint in selected:
        panel = dict(m=m, n=n, ctas=(m // 128) * (n // 128), mac_per_panel=m * n * K)
        _read(stream, dict(type="cpu", fingerprint=fingerprint, **panel))
        panels.append(panel)
    kernels, (start_key, end_key) = _device(stream, sms, (first, second))
    for panel in panels:
        m, n = panel["m"], panel["n"]
        tiles = (m // 8) * (n // 16)
        verification = dict(type="verified", m=m, n=n, sampled_cells=384, transcript_words=tiles * 32)
        if second != LAST:
            verification["second_transcript_words"] = tiles * 32
        else:
            verification["final_xor_words"] = tiles
        _read(stream, verification)

    visits = 4 * len(panels)
    elapsed = [{name: [0.0] * pairs for name in kernels} for _ in panels]
    previous_end = 0
    for pair in range(pairs):
        for position in range(visits):
            step = min(position, visits - 1 - position)
            index = (pair + step // 2) % len(panels)
            panel = panels[index]
            variant = first if (step + pair) % 2 else second
            capacity = kernels[variant]["capacity_ctas"]
            waves, tail = divmod(panel["ctas"] - 1, capacity)
            row = _read(stream, dict(type="sample", pair=pair, position=position, variant=variant,
                                     k=K, reps=reps, waves=waves + 1, last_wave_ctas=tail + 1, **panel),
                        start_key, end_key, "event_ms", "us_per_panel", "nominal_tmac_s")
            start, end = row[start_key], row[end_key]
            _integer(start, max(previous_end, 1), 2**63 - 1)
            _integer(end, start + 1, 2**63 - 1)
            previous_end = end
            ms = _positive(row["event_ms"])
            us = ms * 1000 / reps
            _require(0 < us < math.inf, "invalid event duration")
            rate = panel["mac_per_panel"] / (us * 1e6)
            # The probe prints three independently rounded values at 12 significant digits.
            _require(math.isclose(_positive(row["us_per_panel"]), us, rel_tol=2e-11)
                     and math.isclose(_positive(row["nominal_tmac_s"]), rate, rel_tol=2e-11),
                     "inconsistent event timing")
            elapsed[index][variant][pair] += us / 2
    _read(stream, dict(type="complete", gpu_observed=True, samples=visits * pairs))
    _require(not stream.read(1), "data after completion")

    return summarize(panels, elapsed, pairs, reps, sms, kernels,
                     ptxas_pair=ptxas_pair, stripe_pair=stripe_pair)


def summarize(panels, elapsed, pairs, reps, sms, kernels, *, ptxas_pair=False, stripe_pair=False):
    """Use only the two-visit means to make the arithmetic separately reproducible."""
    (first, second), metric = _comparison(ptxas_pair, stripe_pair)
    results = []
    for panel, times in zip(panels, elapsed):
        metrics = {}
        for name, durations in times.items():
            rate = [panel["mac_per_panel"] / (us * 1e6) for us in durations]
            metrics[name] = dict(us_per_panel=_spread(durations), kernel_tmac_s=_spread(rate))
            # Only the full experiment includes a reference visit in each block.
            if len(panels) > 1:
                work_ratio = panel["mac_per_panel"] / panels[0]["mac_per_panel"]
                ratios = [work_ratio * base / us for base, us in zip(elapsed[0][name], durations)]
                metrics[name]["rate_ratio_to_1536x5120"] = _spread(ratios)
        delta = [100 * (a / b - 1) for a, b in zip(times[first], times[second])]
        results.append(dict(**panel, variants=metrics, **{metric: _spread(delta)}, mirrored_us_per_panel=times))
    return dict(scope="resident_kernel_only", pairs=pairs, reps=reps, sm_count=sms,
                k=K, samples=4 * len(panels) * pairs, kernels=kernels, shapes=results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("path", type=Path)
    parser.add_argument("--shape", default="all", choices=("all", *SHAPES))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--ptxas-pair", action="store_true", help="compare full-transcript O3 and O1")
    modes.add_argument("--stripe-pair", action="store_true", help="compare full-transcript stripe2 and stripe3")
    for option in ("pairs", "reps", "sms"):
        parser.add_argument("--" + option, type=int, required=True)
    args = parser.parse_args(argv)
    try:
        with args.path.open("rb") as stream:
            result = analyze(stream, pairs=args.pairs, reps=args.reps, sms=args.sms,
                             ptxas_pair=args.ptxas_pair, stripe_pair=args.stripe_pair, shape=args.shape)
        output = json.dumps(result, allow_nan=False)
    except (OSError, ValueError, ArithmeticError, RecursionError):
        # Never echo filenames, input lines or private device details.
        print(json.dumps(dict(error="invalid_or_incomplete_gb202_probe")))
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
