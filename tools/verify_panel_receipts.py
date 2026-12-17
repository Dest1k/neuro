#!/usr/bin/env python3
"""Verify synthetic SRBMiner/NEURO captures offline on Linux. No pool credit.

Repeat --verify-dir to check the union. Any overlap fails the series. Only
unique_verified_solutions counts independently verified work across runs.
Legacy rounded captures can be checked but cannot prove exact window edges.
"""

import argparse
import base64
import hashlib
import json
import re
from pathlib import Path
import struct
import subprocess
import sys
import time
import zlib

if __package__:
    from .test_miner_loopback import HEADER, REFERENCE, remaining, require
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_miner_loopback import HEADER, REFERENCE, remaining, require


TARGET = f"{1 << 210:064x}"
NBITS = "0x1b040000"  # 0x040000 << (8 * (0x1b - 3)) == 2**210
CHECKER_SHA256 = "bc0fa4bdfbc5b0d811831c011547db01a90dc3426b4c03604dc8158af91e8452"
SHAPES = {"s": (17922, 62976, 65536, 128), "n": (1024, 8192, 4096, 128),
          "compact": (1536, 5120, 4096, 128)}
TILES = {"s": (16, 12), "n": (8, 16), "compact": (8, 16)}
MAX_RAW = 2 * 1024 * 1024


def _read(path, limit):
    require(not path.is_symlink() and path.is_file(), "missing or unsafe capture file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "oversized capture file")
    return data


def _solution(raw, mode):
    """Identify a tile by both commitments and exact row selections, not its encoding."""
    return solution_for_layout(raw, SHAPES[mode], TILES[mode])


def solution_for_layout(raw, shape, tile):
    """Check both matrix openings against trusted field and tile dimensions."""
    m, n, k, rank = shape
    require(raw[:32] == struct.pack("<4Q", m, n, k, rank), "wrong panel parameters")
    offset = 32

    def word():
        nonlocal offset
        require(offset + 8 <= len(raw), "truncated matrix")
        offset += 8
        return struct.unpack_from("<Q", raw, offset - 8)[0]

    result = []
    stride = k // 1024
    for extent, count in zip((m, n), tile):
        leaves = count * stride
        require(word() == leaves, "unexpected leaf count")
        for _ in range(leaves):
            require(word() == 1024, "unexpected leaf length")
            offset += 1024
        require(word() == leaves, "unexpected leaf index count")
        indices = tuple(word() for _ in range(leaves))
        require(word() == extent * stride, "wrong tree size")
        root = raw[offset:offset + 32]
        offset += 32
        siblings = word()
        require(siblings <= 32 * count, "oversized authentication path")
        offset += siblings * 32
        require(word() == count, "wrong tile shape")
        rows = tuple(word() for _ in range(count))
        require(rows == tuple(sorted(set(rows))) and rows[-1] < extent, "invalid row selection")
        require(indices == tuple(row * stride + i for row in rows for i in range(stride)),
                "leaf indices do not match tile")
        result.append((root, rows))
    require(raw[offset:] in (b"", b"\0"), "trailing proof data")
    return tuple(result)


def metadata_object(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate metadata field")
    return data


def _timing(root, seconds, records):
    path = root / "receipt_ns.json"
    if not path.exists() and not path.is_symlink():
        # Legacy manifests have a fixed job and may include the right endpoint.
        return HEADER, None, None
    raw = _read(path, 64 * 1024)
    data = json.loads(raw, object_pairs_hook=metadata_object)
    require(isinstance(data, dict) and data.get("schema") == "pearl-panel-v2"
            and data.get("target") == TARGET and type(data.get("cert_version")) is int
            and data["cert_version"] == 3,
            "unsupported timing format, target or certificate")
    header, window, stamps = data.get("header"), data.get("window_ns"), data.get("receipt_ns")
    require(isinstance(header, str) and len(header) == 152 and len(bytes.fromhex(header)) == 76,
            "invalid job header")
    require(type(window) is int and window == int(seconds * 1_000_000_000)
            and type(stamps) is list and len(stamps) == len(records)
            and data.get("raw_sha256") == [row[1] for row in records], "timing manifest mismatch")
    previous = 0
    for stamp, record in zip(stamps, records):
        require(type(stamp) is int and previous <= stamp < window
                and round(stamp / 1_000_000_000, 4) == record[0], "invalid nanosecond receipt")
        previous = stamp
    return header.lower(), stamps, dict(timing_sha256=hashlib.sha256(raw).hexdigest(),
                                        start_ns=data.get("start_ns"),
                                        acknowledged_frames=data.get("acknowledged_frames"))


def _match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII)


def _index(value):
    return type(value) is int and 0 <= value < 2**31


def trial_identity(info, mode, compact, seconds, receipts):
    """Validate the sanitized report again when grouping independently checked captures."""
    require(isinstance(info, dict) and info.get("schema") == "pearl-panel-trial-v1"
            and info.get("engine") == mode and info.get("compact") is compact
            and type(info.get("seconds")) is int and info["seconds"] == seconds
            and seconds <= (117 if mode == "n" else 120), "inconsistent trial or duration")
    require(all(type(info.get(k)) is bool for k in ("batch", "progress", "attempt_timing")),
            "invalid trial flags")
    batch, progress, timed = info["batch"], info["progress"], info["attempt_timing"]
    run_mode, srb_id = info.get("run_mode"), info.get("srb_id")
    pipe = info.get("pipe", False)
    require(type(pipe) is bool, "invalid pipe flag")
    if pipe:
        require(run_mode == "controlled" and type(info.get("pipe_sequence")) is int
                and 2 <= info["pipe_sequence"] < 2**63 and type(info.get("pipe_closed_at_exit")) is bool,
                "incomplete or invalid pipe evidence")
    else:
        require("pipe_sequence" not in info and "pipe_closed_at_exit" not in info, "unexpected pipe evidence")
    if mode == "s":
        require(run_mode == "srb" and _index(srb_id) and not (batch or compact or progress or timed),
                "invalid SRB trial")
    else:
        require(srb_id is None and (
            (run_mode == "controlled" and compact and progress and not batch)
            or (run_mode == "standalone" and not timed and (batch or not compact))),
            "invalid NEURO trial")
    require(_index(info.get("device_index"))
            and _match(r"[a-f0-9]{8}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]", info.get("pci_bus_id"))
            and _match(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}", info.get("driver_version")),
            "invalid trial device")
    require(all(_match("[0-9a-f]{64}", info.get(k)) for k in (
                "gpu_sha256", "executable_sha256", "capture_sha256", "trial_sha256",
                "manifest_sha256", "timing_sha256"))
            and (_match("[0-9a-f]{64}", info.get("stdout_sha256")) if progress
                 else info.get("stdout_sha256") is None), "invalid trial digest")
    require(type(info.get("start_ns")) is int and 0 <= info["start_ns"] < 2**63
            and type(info.get("acknowledged_frames")) is int
            and receipts <= info["acknowledged_frames"] <= 512, "invalid trial timing or ACK count")
    host = tuple(info[k] for k in ("gpu_sha256", "device_index", "pci_bus_id",
                                    "driver_version", "capture_sha256"))
    return host, (run_mode, batch, progress, timed, pipe, srb_id, info["executable_sha256"])


def _check_arguments(args, info):
    if info["engine"] == "s":
        require(type(args) is list and len(args) == 14
                and _match(r"127\.0\.0\.1:[1-9][0-9]{0,4}", args[6])
                and int(args[6].split(":")[1]) <= 65535, "invalid loopback endpoint")
        expected = ["--disable-cpu", "--algorithm", "pearl", "--gpu-intensity", "31",
                    "--pool", args[6], "--wallet", "loopback-neuro-worker",
                    "--disable-worker-watchdog", "--log-file", "bench.log", "--gpu-id", str(info["srb_id"])]
    else:
        expected = ["--config", "profile.json", "--compact" if info["compact"] else "--wide"]
        if info["batch"]:
            expected.append("--batch")
        if info["progress"]:
            expected.append("--progress")
        if info["run_mode"] == "controlled":
            expected.extend(["--inference-pipe"] if info.get("pipe") else ["--inference-state", "rate.state"])
            expected.append("--drain-events")
        if info["attempt_timing"]:
            expected.append("--attempt-timing")
    require(args == expected, "inconsistent worker arguments")


def _trial(root, mode, compact, seconds, receipts, manifest, timing):
    path = root / "trial.json"
    if not path.exists() and not path.is_symlink():
        return None
    raw = _read(path, 64 * 1024)
    meta = json.loads(raw, object_pairs_hook=metadata_object)
    require(isinstance(meta, dict) and timing and type(seconds) is int
            and meta.get("manifest_sha256") == hashlib.sha256(manifest).hexdigest()
            and meta.get("timing_sha256") == timing["timing_sha256"], "trial does not match capture")
    gpu = meta.get("gpu")
    require(isinstance(gpu, dict)
            and _match(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", gpu.get("uuid"))
            and _match(r"[0-9a-fA-F]{4,8}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", gpu.get("pci_bus_id")),
            "invalid GPU identity")
    domain, address = gpu["pci_bus_id"].lower().split(":", 1)
    # Keep only strictly typed, validated fields. Never echo argv, UUID, paths or stdout.
    fields = ("schema", "engine", "run_mode", "batch", "compact", "progress", "attempt_timing",
              "seconds", "srb_id", "executable_sha256", "capture_sha256", "manifest_sha256")
    require(all(k in meta for k in fields), "incomplete trial metadata")
    info = {k: meta[k] for k in fields}
    info.update({k: meta[k] for k in ("pipe", "pipe_sequence", "pipe_closed_at_exit") if k in meta})
    info.update(timing, trial_sha256=hashlib.sha256(raw).hexdigest(), stdout_sha256=meta.get("stdout_sha256"),
                gpu_sha256=hashlib.sha256(gpu["uuid"].lower().encode("ascii")).hexdigest(),
                pci_bus_id=f"{domain.zfill(8)}:{address}", device_index=gpu.get("index"),
                driver_version=gpu.get("driver_version"))
    trial_identity(info, mode, compact, seconds, receipts)
    _check_arguments(meta.get("argv"), info)
    output = root / "progress.log"
    expected = {}
    if info["progress"]:
        if __package__:
            from .capture_panel_receipts import progress_bytes
        else:
            from capture_panel_receipts import progress_bytes
        expected = progress_bytes(_read(output, 4 << 20), seconds, compact, info["run_mode"] == "controlled",
                                  info["acknowledged_frames"], attempt_timing=info["attempt_timing"],
                                  pipe_sequence=info.get("pipe_sequence"))
    else:
        require(not output.exists() and not output.is_symlink(), "unexpected progress log")
    observed = {k: meta[k] for k in ("stdout_sha256", "counters", "process_progress", "attempt_profile")
                if k in meta}
    require(json.dumps(observed, allow_nan=False, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "progress report differs from worker output")
    return info


def _solution_key(header, solution):
    # A and B have fixed-size roots. Length-prefix both exact selections so the
    # identity is independent of proof encoding, process, engine and run order.
    result = hashlib.sha256(b"pearl-panel-v3\0" + bytes.fromhex(header))
    for root, rows in solution:
        result.update(root)
        result.update(struct.pack(f"<Q{len(rows)}Q", len(rows), *rows))
    return result.hexdigest()


def _official(raw, checker, deadline, *, header=HEADER):
    # The Linux checker opens the supplied path. A pipe keeps proof data off
    # the command line and leaves the original capture directory untouched.
    child = subprocess.run(
        [checker, "--header-hex", header, "--proof-base64-file", "/dev/stdin",
         "--cert-version", "3", "--nbits", NBITS],
        input=base64.b64encode(raw), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"RAYON_NUM_THREADS": "2"}, timeout=min(15, remaining(deadline)))
    if child.returncode or len(child.stdout) > 65536:
        return False
    try:
        report = json.loads(child.stdout)
    except (ValueError, RecursionError):
        return False
    return (isinstance(report, dict) and report.get("verified") is True
            and report.get("verifier") == "official_pearl_verify_plain_proof"
            and report.get("stage") == "verified" and report.get("upstream_commit") == REFERENCE
            and report.get("cert_version") == 3 and report.get("nbits") == NBITS
            and report.get("proof_bytes") == len(raw))


def _verify_panel(verify_dir, reference, *, compact, combined):
    root, checker = Path(verify_dir), Path(reference).resolve(strict=True)
    require(checker.is_file() and hashlib.sha256(checker.read_bytes()).hexdigest() == CHECKER_SHA256,
            "unexpected reference binary")
    manifest_bytes = _read(root / "manifest.json", 128 * 1024)
    manifest = json.loads(manifest_bytes)
    require(type(manifest) is list and len(manifest) == 3, "invalid manifest")
    mode, seconds, records = manifest
    require(mode in ("s", "n") and type(seconds) in (float, int) and 20 <= seconds <= 120
            and type(records) is list and 1 <= len(records) <= 384, "invalid series")
    require(not compact or mode == "n" or combined, "--compact only verifies NEURO captures")
    geometry = "compact" if compact and mode == "n" else mode
    files = [root / f"p{i:03d}.gz" for i in range(len(records))]
    require(set(root.glob("p*.gz")) == set(files), "unexpected proof file set")
    previous = 0
    for record in records:
        require(type(record) is list and len(record) == 3, "invalid receipt")
        stamp, digest, length = record
        require(type(stamp) in (int, float) and previous <= stamp <= seconds
                and type(length) is int and 0 < length <= MAX_RAW, "invalid receipt time or size")
        previous = stamp
    header, stamps, timing = _timing(root, seconds, records)
    trial = _trial(root, mode, geometry == "compact", seconds, len(records), manifest_bytes, timing)
    deadline = time.monotonic() + 300
    solutions, roots, digests = set(), set(), set()
    keys = []
    total_bytes = 0
    for file, (_, digest, length) in zip(files, records):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(_read(file, MAX_RAW + 65536), length + 1)
        require(len(raw) == length and decoder.eof and not decoder.unused_data
                and hashlib.sha256(raw).hexdigest() == digest, "receipt bytes differ")
        solution = _solution(raw, geometry)
        solutions.add(solution)
        roots.add(solution[0][0])
        digests.add(digest)
        total_bytes += len(raw)
        valid = _official(raw, checker, deadline, header=header)
        keys.append(_solution_key(header, solution) if valid else None)

    verified = len(keys) - keys.count(None)
    count = len(records)
    passed = (verified == len(solutions) == len(digests) == count
              and (mode == "s" or len(roots) == count))
    return dict(passed=passed, mode=mode, seconds=seconds, shape=SHAPES[geometry], receipts=count,
                verified=verified, unique_solutions=len(solutions), unique_a_roots=len(roots),
                unique_raw_proofs=len(digests), raw_bytes=total_bytes, nbits=NBITS, cert_version=3,
                upstream_commit=REFERENCE, reference_sha256=CHECKER_SHA256, pool_acceptance_checked=False,
                trial=trial, timing="legacy_rounded_s" if stamps is None else "recv_ns_[0,T)",
                job_sha256=hashlib.sha256(bytes.fromhex(header)).hexdigest(),
                receipt_ns=stamps, solution_keys=keys, unique_verified_solutions=len(set(keys) - {None}))


def verify_panel(verify_dir, reference, *, compact=False):
    return _verify_panel(verify_dir, reference, compact=compact, combined=False)


def verify_panels(verify_dirs, reference, *, compact=False):
    """Check all proofs again, credit each valid solution at most once."""
    captures = []
    seen = set()
    duplicates = 0
    for root in verify_dirs:
        capture = _verify_panel(root, reference, compact=compact, combined=True)
        keys = set(capture["solution_keys"]) - {None}
        duplicates += len(seen & keys)
        seen.update(keys)
        captures.append(capture)
    require(captures, "empty panel series")
    return dict(passed=not duplicates and all(c["passed"] for c in captures), captures=captures,
                unique_verified_solutions=len(seen), duplicates_between_captures=duplicates,
                exact_timing=all(c["receipt_ns"] is not None for c in captures),
                cert_version=3, nbits=NBITS, pool_acceptance_checked=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-dir", required=True, type=Path, action="append")
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--compact", action="store_true", help="require NEURO 1536x5120 proofs")
    args = parser.parse_args()
    try:
        if len(args.verify_dir) == 1:
            result = verify_panel(args.verify_dir[0], args.reference, compact=args.compact)
        else:
            result = verify_panels(args.verify_dir, args.reference, compact=args.compact)
    except (OSError, ValueError, OverflowError, RecursionError, zlib.error, subprocess.TimeoutExpired):
        result = dict(passed=False, error="invalid_capture_or_verifier_failure")
    print(json.dumps(result, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
