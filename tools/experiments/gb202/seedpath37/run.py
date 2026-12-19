"""One private starting ledger per round. Alternate execution order, never retry."""

import argparse
import hashlib
import itertools
import json
import os
import subprocess
from pathlib import Path

MODES = ("stock", "seed")
SCENARIOS = ("continuous", "first", "repeat")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def order(pair):
    return MODES if pair % 2 == 0 else MODES[::-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--pairs", type=int, default=24)
    parser.add_argument(
        "--late", action="store_true", help="HOLD on the twelfth edge only"
    )
    args = parser.parse_args()
    if args.pairs <= 0 or args.pairs % 6:
        parser.error("use complete blocks of six pairs")
    prefix = "seedpath37_late" if args.late else "seedpath37"
    binaries = {name: args.build.resolve() / f"{prefix}_{name}" for name in MODES}
    args.work.mkdir(parents=True, exist_ok=False, mode=0o700)
    work = args.work.resolve()
    run = {
        "pairs": args.pairs,
        "late": args.late,
        "affinity": sorted(os.sched_getaffinity(0)),
        "binaries": {m: digest(b) for m, b in binaries.items()},
    }
    (work / "plan.json").write_text(json.dumps(run, sort_keys=True))
    schedules = list(itertools.permutations(("late",) if args.late else SCENARIOS))
    for pair in range(args.pairs):
        root = work / str(pair)
        root.mkdir()

        def execute(mode, scenario, initial, target, root=root):
            with (root / f"{target}.log").open("xb") as log:
                subprocess.run(
                    [binaries[mode], scenario, initial, root / target],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=45,
                    check=True,
                )

        execute("stock", "init", "-", "initial")
        start = root / "initial/ledger.bin"
        original = digest(start)
        for scenario in schedules[pair % len(schedules)]:
            for mode in order(pair):
                execute(mode, scenario, start, f"{scenario}-{mode}")
            for name in ("ledger.bin", "reopened.bin"):
                if digest(root / f"{scenario}-stock" / name) != digest(
                    root / f"{scenario}-seed" / name
                ):
                    raise RuntimeError(f"journal mismatch: {pair} {scenario} {name}")
        if digest(start) != original:
            raise RuntimeError("initial ledger changed")
        print(pair + 1, flush=True)
    if any(digest(b) != run["binaries"][m] for m, b in binaries.items()):
        raise RuntimeError("probe changed during run")


if __name__ == "__main__":
    main()
