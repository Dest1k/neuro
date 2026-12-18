"""Offline paired NDRAIN2 timing for already buffered HOLDs after proof."""
import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from . import check
else:
    sys.path.insert(0, str(HERE))
    import check

CASES = ("trim_joint", "trim_split", "trim_build")


def schedule():
    # Separate processes. Block zero warms both binaries and their dependencies.
    for block in range(5):
        for index, case in enumerate(CASES):
            order = ("base", "after")
            if (block + index) % 2:
                order = order[::-1]
            for arm in order:
                yield block, case, arm


def collect(base, after, out):
    if not __debug__:
        raise RuntimeError("Enable assertions for the fixture checks")
    binaries = {"base": base.resolve(), "after": after.resolve()}
    isolate = HERE.parent / "gapwire_cpu" / "isolate.py"
    with tempfile.TemporaryDirectory(prefix="proofhold-") as directory, out.open(
        "x", encoding="ascii"
    ) as stream:
        root = Path(directory)
        (root / "tmp").mkdir()

        def run(arm, *args):
            return subprocess.run(
                [sys.executable, "-IBS", isolate, binaries[arm] / "proofwork_probe", *args],
                cwd=root, check=True, stdout=subprocess.PIPE, text=True, timeout=16,
            ).stdout

        template = root / "initial"
        run("base", "init", template)
        for seq, (block, case, arm) in enumerate(schedule(), 1):
            ledger = root / str(seq)
            shutil.copyfile(template, ledger)
            generation = f"{seq:032x}"
            output = run(arm, "run", ledger, generation, case, "0", "1")
            stats, _ = check.validate(output, case, 0, 1, generation)
            record = check.evidence(output, case, generation)
            record.update(accepted=int(stats[5]), block=block, arm=arm)
            check.verify_trim(record)
            print(json.dumps(record, separators=(",", ":")), file=stream, flush=True)


def summarize(path):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence replay")
    rows = [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]
    pairs = {}
    for seq, (x, expected) in enumerate(zip(rows, schedule(), strict=True), 1):
        block, case, arm = expected
        assert (x["block"], x["case"], x["arm"]) == expected
        assert x["generation"] == f"{seq:032x}"
        check.verify_trim(x)
        events, _ = check.replay(x)
        if block:
            ack3, ack4 = events[3][-1], events[4][-1]
            pairs.setdefault((block, case), {})[arm] = (
                ack4 - ack3, ack3 - x["commands"][2][2], ack4 - x["commands"][3][2]
            )
    for index, label in enumerate(("ack4-ack3", "ack3-warm", "ack4-trim")):
        before = [p["base"][index] for p in pairs.values()]
        after = [p["after"][index] for p in pairs.values()]
        delta = [y - x for x, y in zip(before, after, strict=True)]
        print(label, "median ms (base, after, paired difference)",
              *(round(statistics.median(v) / 1e6, 4) for v in (before, after, delta)),
              "faster", sum(d < 0 for d in delta), "/", len(pairs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--collect", nargs=2, type=Path, metavar=("BASE", "AFTER"))
    args = parser.parse_args()
    if args.collect:
        collect(*args.collect, args.path)
    summarize(args.path)
