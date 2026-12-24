# SPDX-License-Identifier: MIT
"""Reconstruct two client-side boundaries in the seven THERMAL346 pairs.

Read closed synthetic controls only. Never emit identifiers or absolute times.
No live decisions, controller arrival times, GPU intervals or clock conversion.
"""
import csv
import hashlib
import json
from pathlib import Path
import sys

PAIRS = (("b53", "a44"), ("a45", "b54"), ("b57", "a46"), ("a47", "b58"),
         ("b59", "a48"), ("a52", "b63"), ("a53", "b64"))
CLIENT = "7011f4031159ccc8150ce6b69e4edc0d41c32f0fe8c224c2b97cc6edae4ab5d6"


def require(ok):
    if not ok:
        raise ValueError("unverified two-stream control")


def bounds(start, end, error=0):
    """Bounds on elapsed time. Each endpoint can be off by at most error ns."""
    require(all(type(v) is int and v >= 0 for v in (start, end, error)))
    return max(0, end - start - 2*error), max(0, end + error - max(0, start - error))


def first_and_finish(report):
    # The pinned client records nonblank content even on a finish frame.
    # Restrict to a unique positive-count match strictly before that frame.
    require(all(report[k] is True for k in ("ok", "error_free", "digest_match",
                "stream_id_consistent", "assignment_match", "answer_correct")))
    require("reasoning_first_ns" not in report and report["reasoning_tokens"] == 0)
    require((report["prompt_tokens"], report["cached_tokens"], report["max_tokens"],
             report["completion_tokens"], report["finish_reason"]) == (371, 256, 192, 192, "length"))
    times = tuple(report[k] for k in ("start_ns", "sent_ns", "content_first_ns",
                                     "finish_reason_ns", "usage_ns", "done_ns", "eof_ns"))
    require(all(type(t) is int and t > 0 for t in times))
    require(all(a < b for a, b in zip(times, times[1:])))
    start, sent, first, finish = times[:4]
    samples = report["usage_samples"]
    require(all(type(t) is int and type(n) is int for t, n in samples))
    require(len(samples) >= 3 and samples[0][1] == 0 and samples[-1][1] == 192)
    require(all(t < u and n < m for (t, n), (u, m) in zip(samples, samples[1:])))
    require(sent < samples[0][0] and samples[1][0] == first and samples[-1][0] == finish)
    require(report["chunk_ns"] == [t for t, _ in samples[1:]])
    require(report["content_last_ns"] == finish)
    return start, sent, first, finish


def summarize(reports, order):
    require(len(order) == len(reports) == 2 and len(set(order)) == 2)
    require(all(type(rid) is str and rid.strip() for rid in order))
    require([r["rid"] for r in reports] == order)
    rows = [first_and_finish(r) for r in reports]
    start, sent, first, finish = zip(*rows)
    duration, _ = bounds(max(first), min(finish))
    return dict(start_delta_ns=start[1]-start[0], sent_delta_ns=sent[1]-sent[0],
                first_delta_ns=first[1]-first[0], common_ns=duration)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def replay(root):
    results = []
    profiles = set()
    for pair in PAIRS:
        prior = proof = None
        for label in pair:
            path = root / label
            raw = (path / "measurements.json").read_bytes()
            data = json.loads(raw)
            closed = json.loads((path / "closed.json").read_bytes())
            require(closed["proof"] == digest(raw) and closed["operation"] == data["operation"])
            require(closed["spent"] is True and closed["service_verified"] is True)
            require(data["mode"] == "parallel" and data["leg"] == label[0].upper())
            require(data["success"] is True and data["return_ok"] is True)
            require(data["pair_ref"] == prior and data["pair_proof"] == proof)
            for record in (data, closed):
                require(record["comparison_eligible"] is True and record["delivery_unknown"] is False)
                require(record["delivery"] == record["confirmed_exits"] == record["model_requests"] == 2)
                require(record["hardware_trial"] is label.startswith("b"))
            checks = {}
            for line in (path / "preserved.sha256").read_text().splitlines():
                checksum, name = line.split(maxsplit=1)
                require(name not in checks)
                checks[name] = checksum
            require(checks["preserved/client.py"] == digest((path / "preserved/client.py").read_bytes()) == CLIENT)
            reports = []
            for slot in (1, 2):
                name = f"preserved/client-{slot}-exited.json"
                raw_exit = (path / name).read_bytes()
                require(checks[name] == digest(raw_exit))
                event = json.loads(raw_exit)
                r = event["report"]
                require(event["code"] == 0 and event["rid"] == r["rid"])
                profiles.add((r["profile_sha256"], r["content_sha256"]))
                reports.append(r)
            row = summarize(reports, [c["rid"] for c in data["clients"]])
            marks = data["parallel"]["marks_ns"]
            require(len(marks) == 2)
            for r, mark in zip(reports, marks):
                for name in ("start", "content_first", "content_last"):
                    require(r[name+"_ns"] - min(x["start_ns"] for x in reports) == mark[name])
            require(row["common_ns"] == data["parallel"]["content"]["overlap_ns"])
            results.append(dict(leg=label.upper(), **row))
            prior, proof = label, digest(raw)
    require(len(profiles) == 1)
    return results


if __name__ == "__main__":
    records = replay(Path(sys.argv[1]))
    writer = csv.DictWriter(sys.stdout, fieldnames=records[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
