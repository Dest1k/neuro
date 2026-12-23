"""Compare validation cost per four-card map on a local archived frame list."""
from copy import deepcopy
import json
from pathlib import Path
from statistics import median
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frame_maps import frame_maps


def compare(package, archive):
    sys.path.insert(0, str(package))
    from fleet_drain import _commands
    frames = json.loads(archive.read_bytes())["frames"]
    original = deepcopy(frames)

    def separate():
        return {key: _commands(frames, i, key) for i, key in enumerate("0123")}

    def combined():
        return frame_maps(frames)

    if separate() != combined() or frames != original:
        raise ValueError("maps disagree")
    durations = {separate: [], combined: []}
    for fn in (separate, combined, combined, separate) * 4:
        start = time.perf_counter_ns()
        for _ in range(10):
            fn()
        durations[fn].append((time.perf_counter_ns() - start) / 10**7)
    if frames != original:
        raise ValueError("input changed")
    print("frames", len(frames))
    for fn, runs in durations.items():
        print(fn.__name__, "median ms", round(median(runs), 5), "range", min(runs), max(runs))


if __name__ == "__main__":
    compare(*(Path(p).resolve() for p in sys.argv[1:]))
