# SPDX-License-Identifier: MIT
"""Offline GB202GEO1 checks across process boundaries. No GPU or pool."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(work, *argv, expected=0):
    proc = subprocess.run(argv, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    require(proc.returncode == expected, f"Unexpected exit {proc.returncode} from {Path(argv[0]).name}")
    return proc.stdout


def check_restart(work, native, replay):
    ledger = work / "experiment.ledger"
    first = json.loads(run(work, native, "--write-journal", ledger))
    resumed = json.loads(run(work, native, "--resume-journal", ledger))
    require(first["stage"] == "fresh_write" and resumed["stage"] == "fresh_resume"
            and first["series"] == resumed["resumed_series"] == 1
            and first["next_index"] == resumed["resumed_index"] == 1
            and first["seed_tag"] == resumed["seed_tag"] and len(bytes.fromhex(first["seed_tag"])) == 32
            and resumed["baseline_series"] == 2 and resumed["baseline_index"] == 0,
            "MinerLedger restart changed attempt identity or mixed the two shapes")
    for rows, cols in [(3072, 6016), (1536, 5120), (128, 6016), (384, 128)]:
        path = work / "unexpected.journal"
        event = run(work, replay, "--port", "1", "--journal", path,
                    "--rows", str(rows), "--cols", str(cols), expected=2)
        report = json.loads(event.removeprefix(b"NEURO_EVENT "))
        require(report["event"] == "fatal_error" and "supported replay panel" in report["error"]
                and not path.exists(),
                "Unsupported replay shape reached journal creation")
    print(json.dumps(dict(processes=2, seed_match=True, resumed_index=1, invalid_shapes_rejected=4)))


def check_proof(work, native, reference, build):
    manifest = json.loads(build.read_text(encoding="utf-8"))
    digest = manifest["artifacts"]["reference_checker"]["sha256"]
    require(manifest["passed"] is True and hashlib.sha256(reference.read_bytes()).hexdigest() == digest,
            "Reference checker differs from the proof build")
    header, encoded = run(work, native, "--export-v3").splitlines()
    raw = base64.b64decode(encoded, validate=True)
    require(header.decode("ascii") == bytes((11 + 7 * i) % 256 for i in range(76)).hex()
            and struct.unpack_from("<5Q", raw) == (1536, 6016, 4096, 128, 32),
            "Wrong v3 fixture, dimensions, rank or leaf count")
    artifact = work / "last.b64"
    artifact.write_bytes(encoded)
    for bits, accepted in (("0x1e1fffff", True), ("0x00000000", False)):
        record = json.loads(run(work, reference, "--header-hex", header.decode("ascii"),
                                "--proof-base64-file", artifact.name, "--cert-version", "3",
                                "--nbits", bits, expected=0 if accepted else 1))
        require(record["upstream_commit"] == "0dbdb2ffd8b81193a5079bb67a59aecc10ad501c"
                and record["verifier"] == "official_pearl_verify_plain_proof"
                and record["verified"] is accepted and record["cert_version"] == 3
                and record["nbits"] == bits, "Wrong reference verifier or outcome")
        if accepted:
            require(record["stage"] == "verified" and record["proof_bytes"] == len(raw),
                    "Reference proof size mismatch")
        else:
            require(record["stage"] == "verification" and "difficulty target" in record["error"],
                    "Zero target failed for an unrelated reason")
    print(json.dumps(dict(official_accept=True, zero_target_rejected=True, proof_bytes=len(raw),
                          proof_sha256=hashlib.sha256(raw).hexdigest())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--reference", type=Path)
    parser.add_argument("--build-report", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="geo1-") as directory:
        if args.replay:
            check_restart(Path(directory), args.native.resolve(), args.replay.resolve())
        elif args.build_report:
            check_proof(Path(directory), args.native.resolve(), args.reference.resolve(), args.build_report)
        else:
            parser.error("--reference requires --build-report")
