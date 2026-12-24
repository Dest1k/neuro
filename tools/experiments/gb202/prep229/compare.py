"""Run the same compact CPU fixture in both variants in ABBA order."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess


def run(executable):
    result = subprocess.run([str(executable)], check=True, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    fields = dict(field.split("=", 1) for field in result.stdout.split())
    return int(fields["ns"]), fields["digest"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("original", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--samples", type=int, default=8)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("samples must be positive")
    times = {"original": [], "candidate": []}
    digests = {"original": [], "candidate": []}
    for index in range(args.samples):
        order = (("original", "candidate") if index % 2 == 0 else ("candidate", "original"))
        for name in order:
            ns, sink = run(args.original if name == "original" else args.candidate)
            times[name].append(ns)
            digests[name].append(sink)
    if len(set(digests["original"])) != 1 or len(set(digests["candidate"])) != 1:
        raise RuntimeError("output digest changed within one variant")
    if digests["original"][0] != digests["candidate"][0]:
        raise RuntimeError("output digest differs between variants")
    original = statistics.median(times["original"])
    candidate = statistics.median(times["candidate"])
    print(json.dumps(dict(samples=args.samples, digests_equal=True,
                          original_median_ns=original, candidate_median_ns=candidate,
                          candidate_minus_original_ns=candidate - original,
                          original_median_s=candidate / original), sort_keys=True))


if __name__ == "__main__":
    main()
