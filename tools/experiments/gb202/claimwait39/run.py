"""Run extended ROLLCOST14 with a private ledger per pair and no retries."""

import argparse
import hashlib
import itertools
import json
import os
import subprocess
from pathlib import Path

MODES = ("off", "on")
CASES = ("continuous", "hold", "resume")
CHECKS = ("file", "dir", "file_ack", "dir_ack", "reclaim", "swap", "stop", "eof")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def modes(pair):
    return MODES if pair % 2 == 0 else MODES[::-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--checks", action="store_true")
    args = parser.parse_args()
    binaries = {
        mode: (args.build / mode / "claimwait39").resolve(strict=True) for mode in MODES
    }
    args.work.mkdir(exist_ok=False, mode=0o700)
    work = args.work.resolve()
    plan = {
        "affinity": sorted(os.sched_getaffinity(0)),
        "binaries": {m: digest(f) for m, f in binaries.items()},
    }
    if args.checks:
        plan["checks"] = CHECKS
        pairs = 1
    else:
        plan["pairs"] = {**dict.fromkeys(CASES, 48), "slow": 12}
        pairs = 48
    (work / "plan.json").write_text(json.dumps(plan, sort_keys=True))
    schedules = list(itertools.permutations(CASES))
    for pair in range(pairs):
        root = work / str(pair)
        root.mkdir()

        def execute(mode, case, start, output, root=root):
            with (root / f"{output}.log").open("xb") as log:
                subprocess.run(
                    [binaries[mode], case, mode, start, root / output],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=45,
                )

        execute("off", "init", "-", "initial")
        start = root / "initial" / "ledger.bin"
        original = digest(start)
        if args.checks:
            for case in CHECKS:
                execute("on", case, start, case)
                print(case, flush=True)
        else:
            schedule = list(schedules[pair % 6])
            if pair % 8 in (0, 3):
                schedule.insert((pair // 8) % 4, "slow")
            for case in schedule:
                for mode in modes(pair):
                    execute(mode, case, start, f"{case}-{mode}")
                for name in ("ledger.bin", "reopened.bin"):
                    if len({digest(root / f"{case}-{m}" / name) for m in MODES}) != 1:
                        raise ValueError(f"{pair} {case} {name} mismatch")
        if digest(start) != original:
            raise ValueError("initial ledger changed")
        print(pair + 1, flush=True)
    if any(digest(f) != plan["binaries"][m] for m, f in binaries.items()):
        raise RuntimeError("binary changed")


if __name__ == "__main__":
    main()
