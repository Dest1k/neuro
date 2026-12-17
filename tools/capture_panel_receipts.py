#!/usr/bin/env python3
"""Capture one single-GPU Pearl loopback trial under the owner's GPU lease.

No public shares or personal profiles. Use a fresh directory per sample.
Keep receipt_ns.json alongside manifest.json. The latter remains readable by
older tools. A local receipt counts only after independent verification.
"""
import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_miner_loopback import HEADER, require
else:
    from .test_miner_loopback import HEADER, require

JOB = dict(job_id="offline", header=HEADER, target=f"{1 << 210:064x}", cert_version=3)
WALLET = "loopback-neuro-worker"
MAX_FRAME = 4 << 20
MAX_RAW = 3_000_000


def decode(token, *, compact=False):
    payload = base64.b64decode(token, validate=True)
    if payload.startswith(b"\x1f\x8b"):
        decoder = zlib.decompressobj(31)
        raw = decoder.decompress(payload, MAX_RAW + 1)
        require(decoder.eof and not decoder.unused_data, "bad gzip proof")
    else:
        raw = payload
        payload = gzip.compress(raw, 1, mtime=0)
    require(40 < len(raw) <= MAX_RAW, "invalid proof size")
    if compact:
        require(raw[:40] == struct.pack("<5Q", 1536, 5120, 4096, 128, 32),
                "expected a compact NEURO proof")
    return payload, len(raw), hashlib.sha256(raw).hexdigest()


def _header(value):
    require(isinstance(value, str) and len(value) == 152 and len(bytes.fromhex(value)) == 76,
            "expected a 76-byte header")
    return value.lower()


def capture(sock, seconds, folder, *, drain=False, compact=False, header=HEADER):
    job = dict(JOB, header=_header(header))

    def send(**fields):
        sock.sendall((json.dumps(dict(jsonrpc="2.0", **fields)) + "\n").encode())

    sock.settimeout(7)
    with sock.makefile("rb") as stream:
        first = json.loads(stream.readline(5000))
        require(first["method"] == "mining.authorize" and first["params"]["wallet"].startswith(WALLET),
                "unexpected local miner")
    send(id=first["id"], result=True, type="v2", error=None)
    send(method="mining.notify", params=job)
    start_ns = time.perf_counter_ns()
    window_ns = int(seconds * 1_000_000_000)
    end_ns = start_ns + window_ns + (7_000_000_000 if drain else 0)
    receipt_ns = []
    pending = bytearray()
    ids, digests, rows = set(), set(), []
    sock.settimeout(.18)
    while time.perf_counter_ns() < end_ns:
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        # A complete line arrives with the recv containing its newline. Frames
        # in one read share this timestamp even if writing the first is slow.
        elapsed_ns = time.perf_counter_ns() - start_ns
        if not chunk and elapsed_ns >= window_ns:
            break
        require(chunk, "miner disconnected early")
        pending.extend(chunk)
        require(len(pending) <= MAX_FRAME, "oversize frame")
        while b"\n" in pending:
            line, _, pending = pending.partition(b"\n")
            frame = json.loads(line)
            request = frame["id"]
            require(frame.get("method") == "mining.submit" and request not in ids and
                    frame["params"]["job_id"] == JOB["job_id"], "invalid submission")
            require(len(ids) < 512, "frame limit reached")
            ids.add(request)
            if 0 <= elapsed_ns < window_ns:
                require(len(rows) < 384, "receipt limit reached")
                payload, length, digest = decode(frame["params"]["plain_proof"], compact=compact)
                require(digest not in digests, "repeated proof")
                digests.add(digest)
                with (folder / f"p{len(rows):03d}.gz").open("xb") as out:
                    out.write(payload)
                receipt_ns.append(elapsed_ns)
                rows.append([round(elapsed_ns / 1_000_000_000, 4), digest, length])
            send(id=request, result=True, error=None)
    timing = dict(schema="pearl-panel-v2", window_ns=window_ns, receipt_ns=receipt_ns,
                  raw_sha256=[row[1] for row in rows], header=job["header"],
                  cert_version=job["cert_version"], target=job["target"])
    with (folder / "receipt_ns.json").open("x", encoding="ascii") as out:
        json.dump(timing, out)
    return rows


def validate_mode(mode, batch, compact):
    require(mode in ("n", "s"), "unknown engine")
    require(not batch or mode == "n", "--batch is only available for NEURO")
    require(not compact or batch, "--compact requires NEURO --batch")


def command(mode, exe, port, work, batch=False, compact=False):
    validate_mode(mode, batch, compact)
    if mode == "s":
        return [exe, "--disable-cpu", "--algorithm", "pearl", "--gpu-intensity", "31",
                "--pool", f"127.0.0.1:{port}", "--wallet", WALLET,
                "--disable-worker-watchdog", "--log-file", str(work / "bench.log")]
    config = dict(pool_host="127.0.0.1", pool_port=port, tls=False, wallet=WALLET,
                  worker="fixture", backend="cuda", rows=1024, cols=1024,
                  device=0, journal="probe.ledger")
    (work / "profile.json").write_text(json.dumps(config), encoding="ascii")
    return [exe, "--config", "profile.json", "--compact" if compact else "--wide"] + (["--batch"] if batch else [])


def trial(mode, exe, seconds, folder, batch=False, compact=False, *, header=HEADER):
    header = _header(header)
    validate_mode(mode, batch, compact)
    # NEURO counts startup and shutdown against its 120 s process timer.
    require(20 <= seconds <= 120 and (mode != "n" or seconds <= 117),
            "timed NEURO captures allow 20..117 s plus 3 s for startup and shutdown")
    folder.mkdir(mode=0o700)
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(seconds + 3))
    with tempfile.TemporaryDirectory(prefix="neuro-trial-") as root, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(30)
        work = Path(root)
        args = command(mode, exe, listener.getsockname()[1], work, batch, compact)
        if compact:
            profile = (work / "profile.json").read_bytes()
        with subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                with listener.accept()[0] as link:
                    rows = capture(link, seconds, folder, drain=mode == "n",
                                   compact=compact, header=header)
                    if mode == "n":
                        # No receipt after the cutoff participates in the sample.
                        require(proc.wait(timeout=2) == 0, "miner did not exit cleanly")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
        if compact:
            journal = work / "probe.ledger.compact1536"
            require((work / "profile.json").read_bytes() == profile and not (work / "probe.ledger").exists()
                    and journal.is_file() and journal.stat().st_size > 0,
                    "expected an unchanged profile and separate compact journal")
    with (folder / "manifest.json").open("x", encoding="ascii") as out:
        json.dump([mode, seconds, rows], out)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--engine", choices=("neuro", "srb"), required=True)
    parser.add_argument("--seconds", type=int, default=62)
    parser.add_argument("--header-hex", default=HEADER, type=_header, help="76-byte synthetic job header")
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--compact", action="store_true", help="use NEURO 1536x5120 with --batch")
    parser.add_argument("--capture-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.compact and (not args.batch or args.engine != "neuro"):
        parser.error("--compact requires --engine neuro --batch")
    exe = args.miner.resolve(strict=True)
    with exe.open("rb") as src:
        sha = hashlib.file_digest(src, "sha256").hexdigest()
    require(args.sha256.lower() == sha, "unexpected miner executable")
    mode = "n" if args.engine == "neuro" else "s"
    count = trial(mode, exe, args.seconds, args.capture_dir, batch=args.batch,
                  compact=args.compact, header=args.header_hex)
    print(json.dumps(dict(engine=args.engine, batch=args.batch, receipts=count, seconds=args.seconds,
                          executable_sha256=sha, verified=False, pool_acceptance_checked=False,
                          **({"compact": True} if args.compact else {}))))


if __name__ == "__main__":
    main()
