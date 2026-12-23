# SPDX-License-Identifier: MIT
"""Read closed BURST137 copies without invoking MinerLedger recovery.

Usage: python3 -IBS journal_pair.py PAIR_DIRECTORY LEDGER_HASH25
The second argument is the same BLAKE3 helper used by FOLD26 replay.
"""
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import sys


SCOPE = b"offline-burst137"
JOB = struct.pack("<I", len(SCOPE)) + SCOPE
FRAME = b"neuro/miner-ledger/frame/v1"
NAMES = ("template", "first", "second")
HELPER_SHA256 = "12ed5ab3ab8725db19f27cf0093bcaed0bd6c4b09bd17a73f6ac712ddfff83d1"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(helper):
    binary = Path(helper).absolute()
    need(binary.is_file() and binary.resolve() == binary and binary.stat().st_size <= 1024**2
         and sha256(binary.read_bytes()).hexdigest() == HELPER_SHA256, "unexpected ledger_hash25")

    def b3(raw):
        result = subprocess.run([binary], input=raw, stdout=subprocess.PIPE,
                                env={}, check=True, timeout=5).stdout
        need(len(result) == 32, "invalid BLAKE3 output")
        return result

    return b3


def frame(raw, b3):
    need(len(raw) >= 44 and raw[:8] == b"NMLEDG01" and
         struct.unpack_from("<I", raw, 8)[0] == len(raw) - 44, "invalid checkpoint frame")
    body = raw[12:-32]
    need(b3(FRAME + body) == raw[-32:], "checkpoint checksum")
    return body


def check_folded_pair(directory, b3, *, scope, cancelled):
    """Match both closed copies to the same template and exact per-arm counts."""
    job = struct.pack("<I", len(scope)) + scope
    folder = Path(directory).absolute()
    need(folder.is_dir() and folder.resolve() == folder, "expected copy directory")
    entries = {item.name for item in folder.iterdir()}
    need(entries in (set(NAMES), set(NAMES) | {name + ".lock" for name in NAMES}),
         "incomplete pair or unexpected sidecars")
    bodies, digests = {}, {}
    for name in sorted(entries):
        path = folder / name
        need(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
             "expected independent regular files")
        if name.endswith(".lock"):
            need(path.stat().st_size == 0, "nonempty lock")
            continue
        with path.open("rb") as stream:
            raw = stream.read(4097)
        need(len(raw) <= 4096, "oversized checkpoint")
        bodies[name] = frame(raw, b3)
        digests[name] = sha256(raw).hexdigest()

    # Build exactly the sole allowed header_body() for each checkpoint.
    # Only the random ledger root varies. Runner uses a 76-byte header filled
    # with 42, target 1, certificate version 3 and the fixed fullK shape.
    offset = 1 + len(job)
    root = bodies["template"][offset:offset+32]
    need(len(root) == 32 and any(root), "missing initial ledger root")
    fp = b3(b"neuro/miner/job/v1" + scope + b"*" * 76 + bytes(31) + b"\x01"
            + struct.pack("<III", 3, 1536, 5120))
    seed = b3(b"neuro/miner/series/v1" + root + fp + struct.pack("<Q", 0))
    # Connection 1, next id 2, one job, next job series 1.
    common = job + root + struct.pack("<QQI", 1, 2, 1) + fp + struct.pack("<Q", 1)
    free = struct.pack("<6BQI", 0, 1, 0, 0, 0, 0, 0, 0)
    initial = b"\x01" + common + struct.pack("<IQQ", 1, 1, 0) + fp + job + seed + free * 64
    need(bodies["template"] == initial, "unexpected template")

    # No open series or cold pages. Folded fields are misses, accepted,
    # cancelled, rejected, discarded, interrupted and errors, in that order.
    for name, count in zip(("first", "second"), cancelled, strict=True):
        terminal = b"\x04" + common + struct.pack("<II7Q", 0, 0, 64-count, 0, count, 0, 0, 0, 0)
        need(bodies[name] == terminal, f"{name}: wrong series or terminal outcomes")
    return digests


def verify(directory, b3):
    """Check one job, one initial series and two identical FOLD26 summaries."""
    digests = check_folded_pair(directory, b3, scope=SCOPE, cancelled=(1, 1))
    # Folded counts cannot identify the cancelled index. The runner and
    # trace supply that detail. Never add duplicate arms or claim pool credit.
    return dict(sha256=digests, per_arm=dict(completed=63, cancelled=1),
                repeated_job=True, pool_acceptance_checked=False)


if __name__ == "__main__":
    folder, helper = sys.argv[1:]
    print(json.dumps(verify(folder, checksum(helper)), sort_keys=True))
