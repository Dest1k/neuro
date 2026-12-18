#!/usr/bin/env python3
"""Verify a completed bench_fleet_window capture offline with pearl-proof-check.

Receipt time is when the local peer received the frame. A positive same-GPU
counter interval containing that time does not locate the start of the attempt.
Per-request counts are descriptive and may overlap. The decode verdict uses
disjoint progress intervals and independently replayed worker transitions.
"""
import argparse
import base64
from bisect import bisect_left
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zlib

if __package__:
    from .bench_pearl_peer import HEADER, MAX_PROOFS, NBITS, STOCK_JOB
    from .fleet_geometry import FleetGeometry
    from .fleet_qualification import Limits, qualify_window
    from .fleet_server_evidence import ServerEvidence
    from .fleet_drain import read_drains
    from .fleet_hit_timing import parse_hits, summarize_slowest
    from .test_miner_loopback import LIMIT, REFERENCE, remaining, require
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_pearl_peer import HEADER, MAX_PROOFS, NBITS, STOCK_JOB
    from fleet_geometry import FleetGeometry
    from fleet_qualification import Limits, qualify_window
    from fleet_server_evidence import ServerEvidence
    from fleet_drain import read_drains
    from fleet_hit_timing import parse_hits, summarize_slowest
    from test_miner_loopback import LIMIT, REFERENCE, remaining, require


def _read(path, limit):
    require(not path.is_symlink() and path.is_file(), "missing or unsafe capture file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "oversized capture file")
    return data


def _strict_json(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    def reject_constant(_):
        raise ValueError("nonfinite JSON value")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)


def _server_pin(root, path, manifest):
    # The operator supplies a separately trusted manifest. Neither path may
    # be selected by the capture or discovered automatically in its directory.
    require(path is not None and manifest is not None, "both server inputs are required")
    root = root.resolve(strict=True)
    for item in (path, manifest):
        require(not item.is_symlink() and item.is_file()
                and not item.resolve(strict=True).is_relative_to(root),
                "server input must be separate from the capture")
    require(not path.samefile(manifest), "expected independent manifest")
    pin = _strict_json(_read(manifest, 4096))
    require(type(pin) is dict and set(pin) == {"sha256", "source_id", "request_ids"},
            "unexpected server manifest fields")
    return ServerEvidence(path=path, **pin)


def _verify(raw, reference, work, deadline, *, stock_difficulty=False):
    nbits = STOCK_JOB["nbits"] if stock_difficulty else NBITS
    proof = work / "share.b64"
    proof.write_bytes(base64.b64encode(raw))
    result = subprocess.run(
        [reference, "--header-hex", HEADER, "--proof-base64-file", proof.name,
         "--cert-version", "3", "--nbits", nbits], cwd=work, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=min(15, remaining(deadline)),
        env=dict(os.environ, RAYON_NUM_THREADS="2"))
    if result.returncode or len(result.stdout) > 65536:
        return False
    try:
        report = json.loads(result.stdout)
    except (ValueError, RecursionError):
        return False
    return (isinstance(report, dict) and report.get("verified") is True
            and report.get("verifier") == "official_pearl_verify_plain_proof"
            and report.get("stage") == "verified" and report.get("upstream_commit") == REFERENCE
            and report.get("cert_version") == 3 and report.get("nbits") == nbits
            and report.get("proof_bytes") == len(raw))


def _totals_match(output, counters):
    """Match the sole complete native footer against validated manifest integers."""
    if not output.endswith(b"\n") or output.count("Сеанс завершён".encode("utf-8")) != 1:
        return False
    # Match the final line only. Diagnostics before it need not be UTF-8.
    start = output.rfind(b"\n", 0, -1) + 1
    final = output[start:-1].removesuffix(b"\r")
    expected = ("Сеанс завершён. Заданий {}, попыток {}, тайлов {}, найдено {}, "
                "отправлено {}, принято {}, отклонено {}, устарело {}, без ответа {}.")
    return final == expected.format(*counters).encode("utf-8")


def _progress(output, resumes):
    rows = []
    for line in output.splitlines():
        if line.startswith(b"NPROG1 "):
            stamp, tiles, duty = map(int, line.split()[1:])
            require(stamp >= 0 and tiles >= 0 and -2 <= duty <= 1000, "invalid progress")
            require(not rows or (stamp > rows[-1][0] and tiles >= rows[-1][1]),
                    "non-monotonic progress")
            rows.append((stamp, tiles, duty))
        elif line.startswith(b"NRESUME1 "):
            # Only read_drains can validate these against the publication
            # history. An invalid resume must not erase the proof verdict.
            fields = line.split()[1:]
            if len(fields) == 4 and all(v.isdigit() and len(v) <= 19 for v in fields):
                seq, done, admitted, _ = map(int, fields)
                resumes[seq] = (admitted, done)
    return rows


def _counts(receipts, progress, first=0, last=2**63 - 1):
    """Only credit progress brackets wholly within the requested time range."""
    by_device = {}
    for gpu, events in receipts.items():
        selected = [(t, valid) for t, valid in events if first <= t <= last]
        stamps = [t for t, valid in selected if valid]
        rows = [(t, n) for t, n, _ in progress[gpu] if first <= t <= last]
        intervals = [(a, b) for a, b in zip(rows, rows[1:]) if b[0] - a[0] <= 200_000_000]
        increasing = [(a[0], b[0]) for a, b in intervals if b[1] > a[1]]
        # Include both endpoints but count a receipt at a shared boundary once.
        ends = [end for _, end in increasing]
        matches = 0
        for stamp in stamps:
            i = bisect_left(ends, stamp)
            if i < len(ends) and increasing[i][0] <= stamp:
                matches += 1
        by_device[gpu] = dict(receipts=len(selected), verified=len(stamps),
                              with_progress=matches if intervals else None)
    total = {field: sum(row[field] for row in by_device.values()) for field in ("receipts", "verified")}
    known = all(row["with_progress"] is not None for row in by_device.values())
    total["with_progress"] = sum(row["with_progress"] for row in by_device.values()) if known else None
    return dict(total, per_device=by_device)


def verify_window(root, reference, timeout=300, *, limits=None, server_evidence=None,
                  stock_difficulty=False):
    """Return a JSON-safe report. Malformed or incomplete manifests raise ValueError."""
    root, reference = Path(root), Path(reference).resolve(strict=True)
    require(0 < timeout <= 1800, "invalid timeout")
    deadline = time.monotonic() + timeout
    data = _strict_json(_read(root / "result.json", 8 * LIMIT))
    require(data["finished"] is True and data["pool_acceptance_checked"] is False,
            "expected complete offline capture")
    devices = data["devices"]
    geometry = FleetGeometry.from_manifest(data)
    require(1 <= len(devices) <= 8 and all(type(d) is int and d >= 0 for d in devices)
            and len(set(devices)) == len(devices),
            "invalid fleet shape")
    require(set(data["workers"]) == set(map(str, devices)), "unexpected worker set")
    # Select the target from an explicit independent option, never from a capture.
    require(type(stock_difficulty) is bool and ("stock_job" in data) == stock_difficulty,
            "difficulty mode mismatch")
    if stock_difficulty:
        require(limits is None and server_evidence is None and data["stock_job"] == STOCK_JOB
                and len(devices) == 4 and data.get("synthetic_arrivals") is True
                and data["calls"] == [] and "zero" not in data, "expected synthetic stock probe")
    manifest = {}
    expected = set()
    for device in devices:
        key = str(device)
        worker = data["workers"][key]
        records, counters = worker["receipts"], worker["counters"]
        require(not (root / key).is_symlink() and (root / key).is_dir(), "missing worker directory")
        sidecar = root / key / "stock-job.json"
        if stock_difficulty:
            require(_strict_json(_read(sidecar, 4096)) == STOCK_JOB, "stock job mismatch")
        else:
            require(not os.path.lexists(sidecar), "unexpected stock job")
        require(worker["exit"] == 0 and worker["error"] is None and len(records) <= MAX_PROOFS
                and len(counters) == 9 and all(type(n) is int and n >= 0 for n in counters)
                and counters[0] == 1 and counters[1] > 0
                and counters[2] == counters[1] * geometry.tiles_per_attempt
                and counters[3] == counters[4] == counters[5] == len(records) and not any(counters[6:]),
                "inconsistent worker result")
        prior = 0
        for i, (stamp, name) in enumerate(records, 1):
            require(type(stamp) is int and prior <= stamp < 2**63 and name == f"proof-{i}.b64",
                    "invalid receipt")
            prior = stamp
            expected.add(root / key / name)
        manifest[key] = records
    require(set(root.glob("*/proof-*.b64")) == expected, "proof set differs from receipt manifest")

    roots = set()
    receipts, progress, resumes = {}, {}, {}
    timing = data.get("attempt_timing", False)
    hits = {}
    duplicates = 0
    with tempfile.TemporaryDirectory(prefix="neuro-fleet-verify-") as work:
        for key, records in manifest.items():
            events = receipts[key] = []
            for stamp, name in records:
                remaining(deadline)
                encoded = _read(root / key / name, LIMIT)
                try:
                    raw, meta = geometry.decode_proof(encoded)
                except (ValueError, zlib.error):
                    events.append((stamp, False))
                    continue
                valid = _verify(raw, reference, Path(work), deadline, stock_difficulty=stock_difficulty)
                duplicates += int(meta["root_a"] in roots)
                roots.add(meta["root_a"])
                events.append((stamp, valid))
            resumes[key] = {}
            path = root / key / "output"
            output = _read(path, 4 * LIMIT) if path.exists() else b""
            progress[key] = _progress(output, resumes[key])
            # Use the same bytes for progress and totals. A disagreement
            # invalidates measurement without changing proof or drain replay.
            if data.get("drain_events") is True and len(devices) == 4:
                counters = data["workers"][key]["counters"]
                if not _totals_match(output, counters):
                    data["measurement_valid"] = False
                elif timing is True:
                    try:
                        hits[key] = parse_hits(output, counters[3])
                    except ValueError:
                        # Leave this worker out. Never publish partial timing.
                        pass

    result = _counts(receipts, progress)
    result.update(asdict(geometry))
    result.update(ok=bool(expected) and result["verified"] == len(expected) and not duplicates,
                  unique_roots=len(roots), duplicate_roots=duplicates,
                  nbits=STOCK_JOB["nbits"] if stock_difficulty else NBITS,
                  upstream_commit=REFERENCE, pool_acceptance_checked=False, calls=[])
    if stock_difficulty:
        result.update(stock_job=STOCK_JOB.copy(), qualified=False)
        return result
    for call in data["calls"]:
        require(type(call["index"]) is int and type(call["controlled"]) is bool and call["batch"],
                "invalid batch metadata")
        batch = []
        for request in call["batch"]:
            first, last = request["first_ns"], request["last_ns"]
            require(request["ok"] is True and type(first) is int and type(last) is int
                    and 0 <= first < last < 2**63, "invalid request interval")
            counts = _counts(receipts, progress, first, last)
            batch.append(dict(counts, first_ns=first, last_ns=last))
        result["calls"].append(dict(index=call["index"], controlled=call["controlled"], batch=batch))
    # Do not qualify any summary whose per-PID raw events cannot be replayed.
    holds = {}
    if data.get("drain_events") is True:
        try:
            rebuilt = read_drains(root, data, holds=holds)
            require(rebuilt == data["drains"] and "drain_error" not in data, "drain replay mismatch")
            data["drains"] = rebuilt
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            data["drains"] = []
    else:
        data["drains"] = []
    # Pass raw observations privately. Never trust a saved overlap summary.
    evidence = {k: (receipts[k], progress[k], resumes[k], holds.get(k)) for k in manifest}
    result.update(qualify_window(data, result, limits=limits, worker_evidence=evidence,
                                 server_evidence=server_evidence))
    if timing is not False:
        # A late ACK can fail the SLO while the underlying replay is valid.
        # Use the rebuilt, PID-checked events even in that case.
        result["timing_ok"] = (timing is True and len(hits) == 4
                               and result.get("drain_ms", {}).get("n") == 3)
        if result["timing_ok"]:
            result["hit_timing"] = summarize_slowest(data["drains"], hits)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--stock-difficulty", action="store_true",
                        help="require the diagnostic 2**203 job; proof checks only")
    parser.add_argument("--qualification-limits", type=Path,
                        help="require full qualification against a preregistered JSON Limits object")
    parser.add_argument("--server-evidence", type=Path,
                        help="independent server JSON outside the capture directory")
    parser.add_argument("--server-manifest", type=Path,
                        help="trusted external JSON with sha256, source_id and ordered request_ids")
    args = parser.parse_args()
    try:
        limits = None
        if args.qualification_limits:
            limits = Limits(**_strict_json(_read(args.qualification_limits, 4096)))
        pin = None
        if args.server_evidence is not None or args.server_manifest is not None:
            require(limits is not None and limits.require_request_ids
                    and limits.latency == "server_itl_ms", "strict qualification policy required")
            pin = _server_pin(args.root, args.server_evidence, args.server_manifest)
        result = verify_window(args.root, args.reference, args.timeout, limits=limits,
                               server_evidence=pin, stock_difficulty=args.stock_difficulty)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired):
        result = dict(ok=False, error="invalid_capture_or_verifier_failure")
    print(json.dumps(result, allow_nan=False))
    return 0 if result.get("qualified" if args.qualification_limits else "ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
