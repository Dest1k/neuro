#!/usr/bin/env python3
"""Verify one synthetic SRBMiner/NEURO series offline on Linux. No pool credit."""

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


def _official(raw, checker, deadline):
    # The Linux checker opens the supplied path. A pipe keeps proof data off
    # the command line and leaves the original capture directory untouched.
    child = subprocess.run(
        [checker, "--header-hex", HEADER, "--proof-base64-file", "/dev/stdin",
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


def verify_panel(verify_dir, reference, *, compact=False):
    root, checker = Path(verify_dir), Path(reference).resolve(strict=True)
    require(checker.is_file() and hashlib.sha256(checker.read_bytes()).hexdigest() == CHECKER_SHA256,
            "unexpected reference binary")
    manifest = json.loads(_read(root / "manifest.json", 128 * 1024))
    require(type(manifest) is list and len(manifest) == 3, "invalid manifest")
    mode, seconds, records = manifest
    require(mode in ("s", "n") and type(seconds) in (float, int) and 20 <= seconds <= 120
            and type(records) is list and 1 <= len(records) <= 384, "invalid series")
    require(not compact or mode == "n", "--compact only verifies NEURO captures")
    geometry = "compact" if compact else mode
    files = [root / f"p{i:03d}.gz" for i in range(len(records))]
    require(set(root.glob("p*.gz")) == set(files), "unexpected proof file set")
    deadline = time.monotonic() + 300
    solutions, roots, digests = set(), set(), set()
    previous = verified = total_bytes = 0
    for file, record in zip(files, records):
        require(type(record) is list and len(record) == 3, "invalid receipt")
        stamp, digest, length = record
        require(type(stamp) in (int, float) and previous <= stamp <= seconds
                and type(length) is int and 0 < length <= MAX_RAW, "invalid receipt time or size")
        previous = stamp
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(_read(file, MAX_RAW + 65536), length + 1)
        require(len(raw) == length and decoder.eof and not decoder.unused_data
                and hashlib.sha256(raw).hexdigest() == digest, "receipt bytes differ")
        solution = _solution(raw, geometry)
        solutions.add(solution)
        roots.add(solution[0][0])
        digests.add(digest)
        total_bytes += len(raw)
        verified += int(_official(raw, checker, deadline))

    count = len(records)
    passed = (verified == len(solutions) == len(digests) == count
              and (mode == "s" or len(roots) == count))
    return dict(passed=passed, mode=mode, seconds=seconds, shape=SHAPES[geometry], receipts=count,
                verified=verified, unique_solutions=len(solutions), unique_a_roots=len(roots),
                unique_raw_proofs=len(digests), raw_bytes=total_bytes, nbits=NBITS, cert_version=3,
                upstream_commit=REFERENCE, reference_sha256=CHECKER_SHA256, pool_acceptance_checked=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-dir", required=True, type=Path)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--compact", action="store_true", help="require NEURO 1536x5120 proofs")
    args = parser.parse_args()
    try:
        result = verify_panel(args.verify_dir, args.reference, compact=args.compact)
    except (OSError, ValueError, RecursionError, zlib.error, subprocess.TimeoutExpired):
        result = dict(passed=False, error="invalid_capture_or_verifier_failure")
    print(json.dumps(result, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
