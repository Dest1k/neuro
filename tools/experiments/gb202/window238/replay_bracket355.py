# SPDX-License-Identifier: MIT
"""Paired CPU timings of counting only. Never opens proofs or submits work."""
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as reference
from tools.experiments.gb202.window238.bracket355 import Index

RESULT = "04746392acadca9f3ca5ae57eea0e1b507e7b102771cacee3d738a6f428ecfef"
VERIFIER = "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605"


def checked(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError("unexpected evidence")
    return data


def prepare(root):
    checked(Path(reference.__file__), VERIFIER)
    doc = json.loads(checked(root / "result.json", RESULT))
    events, rows = {}, {}
    for gpu in ("0", "1", "2", "3"):
        raw = checked(root / gpu / "output", doc["output_sha256"][gpu])
        rows[gpu] = reference._progress(raw, {})
        # Synthetic validity for identical counting work in both implementations.
        events[gpu] = [(stamp, True) for stamp, _ in doc["workers"][gpu]["receipts"]]
    return events, rows


def compare(events, rows, windows):
    def plain():
        return [reference._counts(events, rows, *w) for w in windows]

    def indexed():
        index = Index(events, rows)
        return [index.count(*w) for w in windows]

    expected = plain()
    samples = []
    for trial in range(28):
        durations = [0, 0]
        for i in ((0, 1) if trial % 2 == 0 else (1, 0)):
            fn = (plain, indexed)[i]
            start = perf_counter_ns()
            actual = fn()
            durations[i] = perf_counter_ns() - start
            if actual != expected:
                raise ValueError("count mismatch")
            del actual
        if trial >= 4:
            samples.append(durations)
    return dict(queries=len(windows), medians_ns=list(map(median, zip(*samples))),
                faster=sum(b < a for a, b in samples), pairs_ns=samples)


def run(root):
    events, rows = prepare(root)
    low = min(values[0][0] for values in rows.values())
    high = max(values[-1][0] for values in rows.values())
    def parts(n):
        times = [low+(high-low)*i//n for i in range(n+1)]
        return list(zip(times, times[1:]))

    cases = {"whole": [()], "whole_plus_2": [()] + parts(2),
             "whole_plus_16": [()] + parts(16), "one_sixteenth": parts(16)[:1]}
    return dict(source="B64", archive_digest=RESULT, synthetic_validity=True,
                synthetic_windows=True, rank_rows=list(map(len, rows.values())),
                rank_receipts=list(map(len, events.values())),
                columns=["reference", "index_build_and_queries"],
                experiments={name: compare(events, rows, windows) for name, windows in cases.items()})


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
