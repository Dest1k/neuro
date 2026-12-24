# SPDX-License-Identifier: MIT
"""Local CPU cost of the proposed replacement clock call; no external I/O."""
import argparse
import json
import statistics
import time


def _boottime_ns():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def _measure(function, samples, batch):
    values = []
    for _ in range(samples):
        started = time.perf_counter_ns()
        if function is None:
            for _ in range(batch):
                pass
        else:
            for _ in range(batch):
                function()
        values.append((time.perf_counter_ns() - started) / batch)
    return values


def _summary(values, baseline):
    return {
        "median_ns_per_call": round(statistics.median(values) - baseline, 3),
        "min_ns_per_call": round(min(values) - baseline, 3),
        "max_ns_per_call": round(max(values) - baseline, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=15)
    parser.add_argument("--batch", type=int, default=10_000)
    args = parser.parse_args()
    if args.samples < 1 or args.batch < 1:
        raise ValueError("positive samples and batch required")
    for _ in range(1000):
        time.monotonic_ns()
        _boottime_ns()
    empty = _measure(None, args.samples, args.batch)
    baseline = statistics.median(empty)
    monotonic = _measure(time.monotonic_ns, args.samples, args.batch)
    boottime = _measure(_boottime_ns, args.samples, args.batch)
    result = {
        "schema": "clockmap384.clock-cost.v1",
        "samples": args.samples,
        "calls_per_sample": args.batch,
        "basis": "batch cost minus median empty-loop cost; local CPU only",
        "monotonic": _summary(monotonic, baseline),
        "boottime": _summary(boottime, baseline),
    }
    result["boottime_minus_monotonic_median_ns"] = round(
        result["boottime"]["median_ns_per_call"]
        - result["monotonic"]["median_ns_per_call"], 3)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
