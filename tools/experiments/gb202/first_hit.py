"""Join verified hits to first work after a grant and to slow stops in PROFILE1.

Run as a script next to board.py. Only pinned, archived observations are read.
A callback completion identifies one attempt within the same worker only.
"""

import argparse
import json
from pathlib import Path

from board import archive, embedded, require, resume, samples


def milliseconds(ns):
    return round(ns / 1e6, 6)


def classify(data):
    summary = resume(data, 8, True)
    require(summary["verified"] == 413 and not summary["qualified"])
    result = json.loads(embedded(data, "result.json"))
    observed = dict(first_attempts=0, first_hits=[], slow_stops=[], stop_observations=0,
                    stopped_on_hit=0, verified=summary["verified"])
    for gpu in range(4):
        _, hits = samples(data, result, gpu, True)
        table = {row[0]: row for row in hits}
        require(len(table) == len(hits))
        output = embedded(data, f"{gpu}/output").splitlines()
        resumes = [list(map(int, line.split()[1:])) for line in output if line.startswith(b"NRESUME1 ")]
        holds = [list(map(int, line.split()[1:])) for line in output if line.startswith(b"NDRAIN1 ")]
        require(len(resumes) == 9 and all(a[1] < b[1] for a, b in zip(resumes, resumes[1:])))
        require(len(holds) == len({row[0] for row in holds}))
        first = set()
        for phase in result["phases"]:
            w = phase["workers"][str(gpu)]
            if phase["name"] in ("warmup", "resume"):
                done = w["first_done_ns"]
                require(resumes[len(first)] == [w["sequence"], done, w["first_admitted_ns"],
                                              w["previous_done_ns"]])
                first.add(done)
                if done in table:
                    h = table[done]
                    observed["first_hits"].append(dict(
                        gpu=gpu, grant_number=len(first), phase=phase["name"],
                        to_proof_ms=milliseconds(h[1] - done),
                        to_after_verify_ms=milliseconds(h[3] - done)))
            if "drain_ns" not in phase:
                continue
            observed["stop_observations"] += 1
            require([w[k] for k in ("sequence", "seen_ns", "admitted_ns", "submit_ns",
                                     "done_ns", "ack_ns")] in holds)
            entry, done = phase["request_in_ns"], w["done_ns"]
            ack = w["ack_ns"] - entry
            require(done <= w["seen_ns"] <= w["ack_ns"] and ack >= 0)
            h = table.get(done)
            require(bool(h) == bool(w["hit"]))
            observed["stopped_on_hit"] += int(bool(h))
            if ack > 5_000_000:
                row = dict(gpu=gpu, epoch=phase["epoch"], first_after_grant=done in first,
                           ack_ms=milliseconds(ack), done_ms=milliseconds(done-entry))
                if h:
                    row.update(before_proof_ms=milliseconds(h[1]-entry),
                               after_proof_ms=milliseconds(h[2]-entry),
                               after_verify_ms=milliseconds(h[3]-entry))
                observed["slow_stops"].append(row)
        require(len(first) == len(resumes))
        observed["first_attempts"] += len(first)
    require(observed["stop_observations"] == 32)
    return observed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_directory", type=Path)
    print(json.dumps(classify(archive(parser.parse_args().archive_directory, "profile1-proof")),
                     indent=2, allow_nan=False))
