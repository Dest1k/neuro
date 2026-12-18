#!/usr/bin/env python3
"""Verify a pair of shares or a full series rollover from a packaged miner on a temporary IPv4 loopback pool."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import tempfile
import time
import zlib


# v3_zero_b header and compact target from native/fixtures/proof_manifest.json.
HEADER = bytes((11 + 7 * i) % 256 for i in range(76)).hex()
NBITS = "0x1e080000"
TARGET = (1 << 235).to_bytes(32, "big").hex()
REFERENCE = "0dbdb2ffd8b81193a5079bb67a59aecc10ad501c"
JOB = {"job_id": "loopback-1024", "header": HEADER, "target": TARGET, "cert_version": 3}
LIMIT = 1024 * 1024
COMPACT = (1536, 5120)
GEO1 = (1536, 6016)
WIDE = (1024, 8192)
HEIGHTS = (1024, 1536, 2048, 4096, 8192)
WIDTHS = (1024, 2048, 4096, 5120, 8192, 16384)


def supported_panel(rows, cols, experimental_gb202geo1=False):
    if experimental_gb202geo1 and (rows, cols) == GEO1:
        return True
    if rows == 1536 or cols == 5120:
        return (rows, cols) == COMPACT
    return rows in HEIGHTS and cols in WIDTHS and (rows == 1024 or cols == 8192)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("loopback deadline exceeded")
    return seconds


def decode(encoded, cols=1024, rows=1024, experimental_gb202geo1=False):
    require(supported_panel(rows, cols, experimental_gb202geo1), "unsupported proof panel")
    require(len(encoded) <= LIMIT, "oversized encoded proof")
    wire = base64.b64decode(encoded, validate=True)
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    raw = decoder.decompress(wire, LIMIT + 1)
    require(len(raw) <= LIMIT and decoder.eof and not decoder.unused_data,
            "expected one bounded gzip member")
    require(raw[:40] == struct.pack("<5Q", rows, cols, 4096, 128, 32),
            "wrong proof shape, rank or A leaf count")
    # 32 A leaves (length + data), index vector, total leaf count, then the root.
    offset = 40 + 32 * (8 + 1024) + 8 + 32 * 8 + 8
    root = raw[offset:offset + 32]
    require(len(root) == 32, "truncated A commitment")
    return raw, {"proof_sha256": hashlib.sha256(raw).hexdigest(), "root_a": root.hex(),
                 "wire_bytes": len(wire), "proof_bytes": len(raw)}


def verify(raw, reference, work, deadline, *, header=HEADER):
    proof = work / "share.b64"
    proof.write_bytes(base64.b64encode(raw))
    result = subprocess.run(
        [reference, "--header-hex", header, "--proof-base64-file", proof.name,
         "--cert-version", "3", "--nbits", NBITS], cwd=work, stdin=subprocess.DEVNULL,
        capture_output=True, timeout=min(15, remaining(deadline)),
        env=dict(os.environ, RAYON_NUM_THREADS="2"))
    require(result.returncode == 0, "pearl-proof-check rejected a submitted proof")
    report = json.loads(result.stdout)
    require(report.get("verified") is True and report.get("stage") == "verified"
            and report.get("upstream_commit") == REFERENCE and report.get("cert_version") == 3
            and report.get("nbits") == NBITS and report.get("proof_bytes") == len(raw),
            "unexpected official verifier report")


def serve(conn, wallet, deadline, state=None, cols=1024, rows=1024, *, count=2, receipt_ms=None,
          experimental_gb202geo1=False):
    pending = bytearray()
    ids = set()

    def receive(method):
        while b"\n" not in pending:
            conn.settimeout(remaining(deadline))
            chunk = conn.recv(65536)
            require(chunk, f"miner disconnected before {method}")
            pending.extend(chunk)
            require(len(pending) <= 2 * LIMIT, "oversized loopback frame")
        line, _, rest = pending.partition(b"\n")
        pending[:] = rest
        frame = json.loads(line)
        request = frame["id"]
        require(frame.get("jsonrpc") == "2.0" and frame.get("method") == method
                and type(request) is int and request > 0 and request not in ids,
                f"unexpected {method} envelope or repeated request ID")
        ids.add(request)
        return request, frame["params"]

    def send(**fields):
        conn.settimeout(remaining(deadline))
        conn.sendall((json.dumps({"jsonrpc": "2.0", **fields}) + "\n").encode())

    request, auth = receive("mining.authorize")
    require(auth["wallet"] == wallet and auth["type"] == "v2", "wrong profile or no v2 offer")
    send(id=request, result=True, type="v2", error=None)
    # Local elapsed times start at notify and stop at receipt of a parsed
    # submission, before decompression, verification or acknowledgement.
    started = time.perf_counter_ns()
    send(method="mining.notify", params=JOB)
    proofs = []
    def grant(seq, duty, release):
        tmp = state.with_suffix(".tmp")
        tmp.write_bytes(f"NIF1 {time.time_ns() // 1_000_000} {seq} {duty} {release}\n".encode("ascii"))
        os.replace(tmp, state)

    if state:
        # One cold attempt followed by a sufficiently long no-launch interval.
        # Pacing at 1/1000 leaves the peer time to revoke the permit.
        grant(1, 1, 0)
    roots = set()
    for _ in range(count):
        request, params = receive("mining.submit")
        require(params["job_id"] == JOB["job_id"], "wrong job_id")
        encoded = params["plain_proof"].encode("ascii")
        if receipt_ms is not None:
            receipt_ms.append(round((time.perf_counter_ns() - started) / 1e6, 3))
        raw, proof = decode(encoded, cols, rows, experimental_gb202geo1)
        require(proof["root_a"] not in roots, "share repeats the A commitment")
        roots.add(proof["root_a"])
        proofs.append((encoded, raw, proof))
        # A local receipt only. Independent verification completes after the miner exits.
        send(id=request, result=True, error=None)
        if state and len(proofs) == 1:
            import select
            grant(2, 0, 1)
            require(not pending and not select.select([conn], [], [], .6)[0],
                    "unexpected frame or disconnect during reclaim")
            grant(3, 1000, 0)
    return proofs


def valid_mode(args):
    shape = (args.rows, args.cols)
    batch = getattr(args, "batch", False)
    compact = getattr(args, "compact", False)
    experimental = getattr(args, "experimental_gb202geo1", False)
    if (experimental and shape != GEO1) or not supported_panel(*shape, experimental):
        return False
    if not args.miner:
        return not (args.wide or compact or batch or args.reclaim)
    if args.wide and shape != WIDE or compact and shape != COMPACT:
        return False
    if shape in (COMPACT, GEO1) and not (batch or args.reclaim):
        return False
    # The reclaim peer grants two attempts and does not refresh the final permit.
    if args.reclaim and getattr(args, "rollover", False):
        return False
    if batch and (shape not in (WIDE, COMPACT, GEO1) or args.reclaim):
        return False
    return args.backend == "cuda" or (shape == (1024, 1024) and not args.reclaim)


def run(args, work, deadline):
    batch = getattr(args, "batch", False)
    compact = getattr(args, "compact", False)
    require(valid_mode(args), "invalid miner profile")
    wallet = "fixture-" + secrets.token_hex(8)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        config = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1], tls=False,
                      wallet=wallet, worker="loopback", backend=args.backend, device=args.device,
                      rows=1024 if compact else args.rows, cols=1024 if args.wide or compact else args.cols,
                      journal="test.ledger")
        (work / "test.json").write_text(json.dumps(config), encoding="ascii")
        count = 66 if getattr(args, "rollover", False) else 2
        env = dict(os.environ, NEURO_MAX_ATTEMPTS=str(count), NEURO_MAX_SECONDS=str(args.timeout))
        command = [args.miner, "--config", "test.json"]
        if args.wide:
            command.append("--wide")
        if compact:
            command.append("--compact")
        if batch:
            command.append("--batch")
        state = work / "test.state" if args.reclaim else None
        if state:
            command.extend(["--inference-state", state, "--release-context"])
        miner = subprocess.Popen(command, cwd=work, env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT)
        try:
            while True:
                require(miner.poll() is None, "miner exited before connecting")
                listener.settimeout(min(0.25, remaining(deadline)))
                try:
                    conn, _ = listener.accept()
                    break
                except socket.timeout:
                    continue
            with conn:
                listener.close()
                receipt_ms = []
                options = {"experimental_gb202geo1": True} if getattr(args, "experimental_gb202geo1", False) else {}
                proofs = serve(conn, wallet, deadline, state, args.cols, args.rows,
                               count=count, receipt_ms=receipt_ms, **options)
                output, _ = miner.communicate(timeout=remaining(deadline))
            require(miner.returncode == 0, "miner did not exit successfully")
        finally:
            if miner.poll() is None:
                miner.kill()
                miner.wait(timeout=3)
            miner.stdout.close()
    suffix = ".compact1536" if compact else ".wide8192" if args.wide else ""
    journal = work / ("test.ledger" + suffix)
    require(json.loads((work / "test.json").read_text(encoding="ascii")) == config
            and journal.is_file() and journal.stat().st_size > 0
            and (not suffix or not (work / "test.ledger").exists()),
            "expected unchanged profile and separate nonempty journal")
    lines = output.decode("utf-8", errors="replace").strip().splitlines()
    counters = [int(x) for x in re.findall(r"\d+", lines[-1])] if lines else []
    require(len(counters) == 9 and counters[:2] == [1, count] and counters[3:] == [count, count, count, 0, 0, 0],
            "unexpected final miner counters " + str(counters))
    max_tiles = count * args.rows * args.cols // 128
    require(counters[2] == max_tiles if args.backend == "cuda" else count <= counters[2] <= max_tiles,
            "unexpected scanned tile count")
    return proofs, dict(backend=args.backend, batch=batch, tiles=counters[2], loopback_acks=count,
                        receipt_ms=receipt_ms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--miner", type=Path)
    source.add_argument("--verify-dir", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reference", type=Path)
    mode.add_argument("--capture-dir", type=Path)
    parser.add_argument("--backend", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--wide", action="store_true", help="test --wide on a 1024 square profile")
    parser.add_argument("--compact", action="store_true",
                        help="test 1536x5120 from a square profile with --batch or --reclaim")
    parser.add_argument("--batch", action="store_true", help="batch standalone CUDA attempts on a supported panel")
    parser.add_argument("--experimental-gb202geo1", action="store_true",
                        help="allow only the separately compiled 1536x6016 experiment")
    parser.add_argument("--rows", type=int, choices=HEIGHTS)
    parser.add_argument("--cols", type=int, choices=WIDTHS + (GEO1[1],))
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--rollover", action="store_true",
                        help="exercise one complete 64-attempt series and two attempts with a new seed")
    parser.add_argument("--reclaim", action="store_true",
                        help="drop worker CUDA context between two proofs without --batch or --rollover")
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 120 or args.device < 0:
        parser.error("timeout must be 1..120 seconds and device must be nonnegative")
    args.rows = args.rows or (COMPACT[0] if args.compact else 1024)
    args.cols = args.cols or (COMPACT[1] if args.compact else 1024)
    if not valid_mode(args):
        parser.error("unsupported mode or shape. 1536-row mining needs CUDA with --batch or --reclaim. "
                     "--reclaim excludes --batch and --rollover")
    if args.verify_dir and not args.reference:
        parser.error("--verify-dir requires --reference")
    if args.reference:
        args.reference = args.reference.resolve(strict=True)
    deadline = time.monotonic() + args.timeout
    with tempfile.TemporaryDirectory(prefix="neuro-loopback-") as directory:
        work = Path(directory)
        names = [f"share{i+1}.b64" for i in range(66 if args.rollover else 2)]
        if args.miner:
            args.miner = args.miner.resolve(strict=True)
            proofs, result = run(args, work, deadline)
        else:
            proofs, result = [], {}
            for name in names:
                path = args.verify_dir / name
                require(path.is_file() and not path.is_symlink(), "invalid capture artifact")
                with path.open("rb") as source_file:
                    encoded = source_file.read(LIMIT + 1)
                proofs.append((encoded, *decode(encoded, args.cols, args.rows,
                                                args.experimental_gb202geo1)))
            require(len({p[2]["root_a"] for p in proofs}) == len(names), "duplicate A commitment")
        require(len(proofs) == len(names), "incomplete loopback proof set")
        if args.capture_dir:
            args.capture_dir.mkdir(parents=True, exist_ok=True)
            for name, (encoded, _, _) in zip(names, proofs):
                with (args.capture_dir / name).open("xb") as target:
                    target.write(encoded)
            result.update(status="captured", verified=False)
        else:
            for _, raw, _ in proofs:
                verify(raw, args.reference, work, deadline)
            result.update(status="verified", verified=True, passed=True, upstream_commit=REFERENCE)
        result.update(size=args.rows, rows=args.rows, cols=args.cols, cert_version=3, gzip=True,
                      experimental_gb202geo1=args.experimental_gb202geo1,
                      pool_acceptance_checked=False,
                      proofs=[p[2] for p in proofs])
    print(json.dumps(result))


if __name__ == "__main__":
    main()
