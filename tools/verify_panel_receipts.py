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


def _timing(root, seconds, records):
    path = root / "receipt_ns.json"
    if not path.exists() and not path.is_symlink():
        # Legacy manifests have a fixed job and may include the right endpoint.
        return HEADER, None
    data = json.loads(_read(path, 64 * 1024))
    require(isinstance(data, dict) and data.get("schema") == "pearl-panel-v2"
            and data.get("target") == TARGET and data.get("cert_version") == 3,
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
    return header.lower(), stamps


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
    manifest = json.loads(_read(root / "manifest.json", 128 * 1024))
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
    header, stamps = _timing(root, seconds, records)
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
                timing="legacy_rounded_s" if stamps is None else "recv_ns_[0,T)",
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
    except (OSError, ValueError, RecursionError, zlib.error, subprocess.TimeoutExpired):
        result = dict(passed=False, error="invalid_capture_or_verifier_failure")
    print(json.dumps(result, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
