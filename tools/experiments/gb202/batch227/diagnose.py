# SPDX-License-Identifier: MIT
"""Read only local profiles after separate verification of delivery, return and FOLD26."""
import json
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "profile212"), str(here.parent / "width219")]
from batch_delta import decompose
from report import report
from compare import WIDTH, summarize

STAGES = ("claim", "run_batch", "prepare_zero_b", "batch_enqueue", "batch_sync",
          "rewrite", "file_sync", "directory_sync", "batch_resident", "batch_clear")


def aggregate(root):
    window = summarize(root)
    width = WIDTH[window["image"]]
    if width != window["profile"]["completions_per_batch"]:
        raise ValueError("unexpected batch geometry")
    profile = report(root)
    cards = profile["cards"]
    if len(cards) != 4 or any(c["issued"] != c["completed"] for c in cards):
        raise ValueError("incomplete local diagnostic slice")
    return dict(width=width, completed=profile["completed"],
                span_ns=sum(c["span_ns"] for c in cards),
                timers={name: {k: sum(c["timers"][name][k] for c in cards)
                               for k in ("calls", "total_ns")} for name in STAGES})


def describe(a, b):
    if (a["width"], b["width"]) != (16, 32):
        raise ValueError("expected width 16 then 32 for the signed difference")
    for item in (a, b):
        if item["timers"]["run_batch"]["calls"] * item["width"] != item["completed"]:
            raise ValueError("not a full-width sample")
    return decompose(a, b)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps([aggregate(Path(p)) for p in sys.argv[1:]], indent=2))
    else:
        samples = json.loads((here / "profiles.json").read_bytes())
        for lo, hi in (("B40", "B41"), ("B45", "B44")):
            print(hi, "minus", lo, "us/completion")
            for name, result in describe(samples[lo], samples[hi]).items():
                print(name, *(round(float(result[k]), 5)
                              for k in ("frequency_us", "cost_us", "delta_us")))
