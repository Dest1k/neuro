# SPDX-License-Identifier: MIT
"""Reproduce width contrasts from anonymized totals or verified profile directories."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "profile212")]
from offsets import offsets
from report import report

PAIRS = (("B40", "B41"), ("B45", "B44"))
FIELDS = dict(prep="prepare_zero_b", enqueue="batch_enqueue", sync="batch_sync", batch="run_batch")


def extract(root):
    """Only for windows with independently verified service recovery and work."""
    data = {}
    for pair in PAIRS:
        for name in pair:
            rows = []
            for rank, card in enumerate(report(root / name.lower())["cards"]):
                timers = card["timers"]
                if not (timers["batch_enqueue"]["calls"] == timers["prepare_zero_b"]["calls"]
                        == card["issued"] == card["completed"]):
                    raise ValueError("incomplete panel or preparation")
                if timers["batch_sync"]["calls"] != timers["run_batch"]["calls"]:
                    raise ValueError("unexpected batch count")
                rows.append(dict(rank=rank, completed=card["completed"], span=card["span_ns"],
                                 **{k: timers[v]["total_ns"] for k, v in FIELDS.items()}))
            data[name] = rows
    return data


def compare(samples, reference):
    output = {}
    for first, last in PAIRS:
        deltas = offsets(samples[first], samples[last])
        for name, width in ((first, 16), (last, 32)):
            rows, ref = samples[name], reference[name]
            if (ref["width"] != width or sum(c["completed"] for c in rows) != ref["completed"]
                    or sum(c["span"] for c in rows) != ref["span_ns"]
                    or any(c["completed"] % width for c in rows)
                    or any(sum(c[key] for c in rows) != ref["timers"][timer]["total_ns"]
                           for key, timer in FIELDS.items())):
                raise ValueError("inconsistent with BATCH227")
        output[last + "-" + first] = deltas
    return output


if __name__ == "__main__":
    ref = json.loads((HERE.parent / "batch227/profiles.json").read_bytes())
    if len(sys.argv) == 2:
        data = extract(Path(sys.argv[1]))
        compare(data, ref)
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        samples = json.loads((HERE / "cards.json").read_bytes())
        print("32-16   rank   host    wait    other   outside   total    absorbed  (us/completion)")
        for pair, cards in compare(samples, ref).items():
            for rank, values in cards.items():
                print(pair, rank, " ".join(f"{float(value):8.3f}" for value in values.values()))
