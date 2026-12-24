# SPDX-License-Identifier: MIT
"""Elapsed host time bounds for the published controlled PROFILE212 slices."""
import json
from pathlib import Path


def bounds(sample):
    """Return inclusive ns bounds. Never add rewrite to its child sync times."""
    def count(value):
        if type(value) is not int or value <= 0:
            raise ValueError("expected positive integer in a completed sample")
        return value

    timers = sample["timers"]
    done = count(sample["completed"])
    span = count(sample["span_ns"])
    width = count(sample["width"])
    if width not in (16, 32):
        raise ValueError("only the measured controlled widths")
    for name in ("run_batch", "claim"):
        if count(timers[name]["calls"]) * width != done:
            raise ValueError("expected one successful claim per full batch")
    writes = count(timers["rewrite"]["calls"])
    if any(count(timers[k]["calls"]) != writes for k in ("file_sync", "directory_sync")):
        raise ValueError("expected one file and directory sync per rewrite")

    def elapsed(name):
        ns = timers[name]["total_ns"]
        if type(ns) is not int or ns < 0:
            raise ValueError("invalid elapsed nanoseconds")
        return ns

    claim = elapsed("claim")
    outside = span - elapsed("run_batch") - claim
    sync = elapsed("file_sync") + elapsed("directory_sync")
    rewrite = elapsed("rewrite")
    if outside < 0 or sync > rewrite or rewrite > claim + outside:
        raise ValueError("inconsistent timer partition")

    def overlap(ns):
        # Even if the entire remainder was spent writing, excess must lie
        # inside claim. Both intervals exclude the controlled run_batch.
        return max(0, ns - outside), min(claim, ns)

    return dict(other_ns=outside, rewrite_ns=overlap(rewrite), sync_ns=overlap(sync))


if __name__ == "__main__":
    samples = json.loads(Path(__file__).with_name("profiles.json").read_bytes())
    print("window claim other rewrite_min rewrite_max fsync_min fsync_max (us/completion)")
    for label, sample in samples.items():
        b = bounds(sample)
        values = (sample["timers"]["claim"]["total_ns"], b["other_ns"],
                  *b["rewrite_ns"], *b["sync_ns"])
        print(label, *(f"{v / (1000 * sample['completed']):.6f}" for v in values))
