#!/usr/bin/env python3
"""Exercise compact CUDA job changes on loopback or verify the capture offline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import capture_panel_receipts as trial, test_miner_loopback as loop
    from .verify_panel_receipts import CHECKER_SHA256
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import capture_panel_receipts as trial
    import test_miner_loopback as loop
    from verify_panel_receipts import CHECKER_SHA256


JOBS = 4
CUT = 3
MAX_SHARES = 128
require = loop.require


def job(index):
    header = bytearray.fromhex(loop.HEADER)
    header[28] ^= index
    return dict(loop.JOB, header=header.hex(), job_id=f"job-{index}",
                target=loop.TARGET if index < JOBS else f"{1:064x}")


def check_order(order):
    require(isinstance(order, list) and 0 < len(order) <= MAX_SHARES and
            all(type(i) is int and 0 <= i < JOBS for i in order), "unexpected job index")
    require(order == sorted(order) and all(order.count(i) >= CUT for i in range(JOBS)),
            "incomplete turnover or submission after a newer job's first receipt")


def check_counts(counters, order):
    check_order(order)
    require(len(counters) == 9 and all(type(n) is int and n >= 0 for n in counters) and
            counters[0] == JOBS + 1 and counters[1] > 0 and
            counters[2] == counters[1] * 61440 and counters[1] >= counters[3] and
            counters[3] == len(order) + counters[7] and
            counters[4:7] == [len(order), len(order), 0] and counters[8] == 0,
            f"unexpected counters {counters}")


def serve(conn, folder, deadline, *, ack_first=False):
    def send(*frames):
        conn.settimeout(loop.remaining(deadline))
        payload = "".join(json.dumps(dict(jsonrpc="2.0", **fields)) + "\n" for fields in frames)
        conn.sendall(payload.encode("ascii"))

    conn.settimeout(loop.remaining(deadline))
    with conn.makefile("rb") as wire:
        auth = json.loads(wire.readline(8192))
        require(auth.get("method") == "mining.authorize" and
                auth["params"]["wallet"].startswith(trial.WALLET) and
                auth["params"]["type"] == "v2", "unexpected local miner")
        ids = {auth["id"]}
        send(dict(id=auth["id"], result=True, type="v2", error=None))
        active = 0
        send(dict(method="mining.notify", params=job(active)))
        order, roots = [], set()
        names = {job(i)["job_id"]: i for i in range(JOBS)}
        while True:
            conn.settimeout(loop.remaining(deadline))
            line = wire.readline(2 * loop.LIMIT)
            if not line:
                break
            require(line.endswith(b"\n") and len(order) < MAX_SHARES, "capture exceeded bounds")
            frame = json.loads(line)
            request, params = frame["id"], frame["params"]
            require(frame.get("method") == "mining.submit" and type(request) is int and
                    request > 0 and request not in ids, "unexpected or repeated frame")
            ids.add(request)
            index = names.get(params["job_id"])
            # Allow packets already in flight until the first receipt for the
            # new job. No old-job packet can follow that receipt on this TCP stream.
            require(index is not None and (order[-1] if order else 0) <= index <= active,
                    "out-of-order or unissued job")
            encoded = params["plain_proof"].encode("ascii")
            _, info = loop.decode(encoded, 5120, 1536)
            require(info["root_a"] not in roots, "repeated A root")
            roots.add(info["root_a"])
            with (folder / f"{len(order)}.b64").open("xb") as out:
                out.write(encoded)
            order.append(index)
            response = dict(id=request, result=True, error=None)
            if index == active and order.count(index) == CUT:
                active += 1
                replacement = dict(method="mining.notify", params=job(active))
                if ack_first:
                    # Same write, in wire order. TCP can still fragment it.
                    send(response, replacement)
                    continue
                send(replacement)
            send(response)
    check_order(order)
    return order


def capture(exe, folder, *, ack_first=False):
    deadline = time.monotonic() + 30
    folder.mkdir(mode=0o700)
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS="10")
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(12)
        args = trial.command("n", exe, listener.getsockname()[1], Path(tmp), True, True)
        with subprocess.Popen(args, cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                with listener.accept()[0] as link:
                    listener.close()
                    order = serve(link, folder, deadline, ack_first=ack_first)
                output, _ = proc.communicate(timeout=loop.remaining(deadline))
                require(proc.returncode == 0, "miner failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=4)
    lines = output.strip().splitlines()
    counters = list(map(int, re.findall(rb"\d+", lines[-1]))) if lines else []
    check_counts(counters, order)
    (folder / "order.json").write_text(json.dumps(order), encoding="ascii")
    return dict(verified=False, ack_first=ack_first, counters=counters,
                counts=[order.count(i) for i in range(JOBS)])


def read(path, limit):
    require(path.is_file() and not path.is_symlink(), "invalid capture artifact")
    with path.open("rb") as source:
        data = source.read(limit + 1)
    require(len(data) <= limit, "oversize artifact")
    return data


def verify(folder, reference):
    require(hashlib.sha256(reference.read_bytes()).hexdigest() == CHECKER_SHA256,
            "unexpected reference checker")
    order = json.loads(read(folder / "order.json", 2048))
    check_order(order)
    require({p.name for p in folder.iterdir()} ==
            {"order.json"} | {f"{i}.b64" for i in range(len(order))}, "unexpected capture contents")
    deadline = time.monotonic() + 90
    roots = set()
    with tempfile.TemporaryDirectory() as tmp:
        for i, index in enumerate(order):
            raw, info = loop.decode(read(folder / f"{i}.b64", loop.LIMIT), 5120, 1536)
            require(info["root_a"] not in roots, "repeated A root")
            roots.add(info["root_a"])
            loop.verify(raw, reference, Path(tmp), deadline, header=job(index)["header"])
    return dict(verified=True, proofs=len(order), counts=[order.count(i) for i in range(JOBS)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--ack-first", action="store_true",
                        help="send the third ACK and the replacement together, in that order")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--miner", type=Path)
    group.add_argument("--reference", type=Path)
    args = parser.parse_args()
    if args.miner:
        exe = args.miner.resolve(strict=True)
        require(hashlib.sha256(exe.read_bytes()).hexdigest() == args.sha256, "miner checksum required")
        result = capture(exe, args.folder, ack_first=args.ack_first)
    else:
        if args.ack_first:
            parser.error("--ack-first only applies during capture")
        result = verify(args.folder, args.reference.resolve(strict=True))
    print(json.dumps(dict(result, pool_acceptance_checked=False)))


if __name__ == "__main__":
    main()
