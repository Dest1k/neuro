"""Measure first GRANT to Compute in matched fresh processes with no injected HOLD."""

import argparse
import csv
import resource
import runpy
import shutil
import tempfile
from pathlib import Path

here = Path(__file__).resolve().parent
execute = runpy.run_path(str(here / "btcontrol.py"))["execute"]
fixture = runpy.run_path(str(here / "prehold.py"))


def cpu_us():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return int((usage.ru_utime + usage.ru_stime) * 1_000_000)


def compare(control, candidate, root):
    template = root / "initial"
    execute(root, control, "init", template)
    for i in range(32):
        generation = f"{i + 1:032x}"
        for mode in (i % 2, 1 - i % 2):
            work = root / f"{i}-{mode}"
            work.mkdir()
            shutil.copyfile(template, work / "job")
            start = cpu_us()
            raw = execute(
                work,
                (control, candidate)[mode],
                "run",
                work / "job",
                generation,
                "warm",
            )
            cpu = cpu_us() - start
            # The fixture calls the grant-only scenario "warm". This process has
            # never prepared the job. Verify a real Bt miss and index zero.
            record = fixture["parse"](raw, "warm", generation, mode, i % 2, i)
            before, call = map(int, fixture["rows"](raw, "metrics")[0][1:3])
            assert fixture["rows"](raw, "attempt") == [["attempt", "0"]]
            (permutation,) = fixture["rows"](raw, "perm")
            perm = int(permutation[1])
            assert before < perm < call
            yield {
                "pair": i,
                "order": i % 2,
                "variant": mode,
                "grant_compute_ns": record["metrics_ns"]["prepare"],
                "prepare_compute_ns": call - before,
                "perm_compute_ns": call - perm,
                "child_cpu_us": cpu,
            }


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "candidate", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory() as tmp,
        args.output.open("x", encoding="ascii", newline="") as out,
    ):
        for i, record in enumerate(
            compare(args.control.resolve(), args.candidate.resolve(), Path(tmp))
        ):
            if not i:
                writer = csv.DictWriter(out, list(record), lineterminator="\n")
                writer.writeheader()
            writer.writerow(record)
