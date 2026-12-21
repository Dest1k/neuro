# SPDX-License-Identifier: MIT
"""Run only the host model and the separate disposable ledger test."""
import copy
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import time

here = Path(__file__).resolve().parent
verifier = runpy.run_path(str(here / "verify.py"))
need, check = verifier["need"], verifier["check"]
build = Path(sys.argv[1]).resolve(strict=True)
host = build / "yield16_host"
env = dict(PATH=os.environ["PATH"], CUDA_VISIBLE_DEVICES="", RAYON_NUM_THREADS="2")
clock = time.monotonic_ns


def invoke(path, fault="", code=0, reply=b"E", mode="--simulate"):
    # Synthetic peer for a CPU-only executable. Never use as a board observer.
    watch, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with watch, child:
        fd = child.fileno()
        watch.settimeout(8)
        start = clock()
        with subprocess.Popen([host, mode, path], env=dict(
                env, YIELD16_FAULT=fault, NEURO_BC_EXIT_FD=str(fd)), pass_fds=(fd,),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            child.close()
            msg = watch.recv(2)
            if code != 2 or reply != b"E":
                need(msg == b"D" and watch.recv(2) == b"", "missing retire")
                watch.sendall(reply)
            else:
                need(not msg, "retired despite fault")
            out, err = proc.communicate(timeout=8)
            need(proc.returncode == code, (fault, proc.returncode, err))
            need(bool(err) == (code == 2) and bool(out) == (code != 2), "unexpected output")
            return out, dict(pid=proc.pid, start_ns=start, end_ns=clock())


def reject(raw, opts):
    try:
        check(raw, **opts)
    except ValueError:
        return
    raise RuntimeError("accepted invalid trace")


def mutate(d, opts):
    changes = [
        ("width", 1), ("cut_index", 18), ("shape", [1536, 5120, 2048]),
        ("pid", True), ("continuous.pending", True), ("yield.pending", 1),
        ("yield.first_index", 17), ("yield.blocked", 0), ("yield.completed", 64),
        ("yield.issued", 62), ("yield.cancelled", False), ("yield.ack_ns", 1),
        ("yield.query_ns", 0), ("yield.drained_ns", 1), ("yield.first_ns", 1),
        ("yield.samples.1.resident", True), ("yield.samples.0.context", 444),
        ("yield.samples.2.stream", 4), ("yield.samples.1.free_bytes", 5 << 30),
        ("continuous.samples.1.total_bytes", 9 << 30), ("yield.samples.2.free_bytes", 0),
    ]
    for path, value in changes:
        obj = copy.deepcopy(d)
        parts = path.split(".")
        for part in parts[:-1]:
            obj = obj[int(part) if part.isdigit() else part]
        obj[parts[-1]] = value
        reject(json.dumps(obj).encode() + b"\n", opts)
    return len(changes)


def contexts():
    # Parser fixtures only. Keep the CPU trace marked as such at all times.
    opts = dict(pid=4, start_ns=1, end_ns=500, loaded=50, sampled=100, resume=300, finished=400)
    def row(t, card, other=None):
        return json.dumps([t, t+1, [card, other, None, None]]).encode() + b"\n"
    def measure(rows):
        return verifier["held_memory"](rows, **opts)
    a, b, clear = row(110, [4, 321]), row(150, [4, 322]), row(420, None)
    need(measure([a, b, clear]) == dict(count=2, min_bytes=321, max_bytes=322), "held memory")
    need(measure([row(10, None), a, b, clear]) == measure([a, b, clear]), "empty startup")
    bad = ([row(60, None), a, b, clear], [row(50, None), a, b, clear],
           [a, b, row(399, None), clear], [a, clear], [a, b], [a, row(120, None), b, clear],
           [a, b, clear, row(450, [4, 321])], [a, row(120, [5, 321]), b, clear],
           [a, row(120, [4, 321], [5, 321]), b, clear], [b, a, clear],
           [a, row(120, [4, 2**64-1]), b, clear])
    for rows in bad:
        try:
            measure(rows)
        except ValueError:
            continue
        raise RuntimeError("accepted wrong context history")


def main():
    contexts()
    need(not host.is_symlink() and b"YIELD16_FAULT\x00" in host.read_bytes()
         and "NEURO_ENABLE_CUDA:BOOL=OFF" in (build / "CMakeCache.txt").read_text().splitlines()
         and b"--isolated-pair\x00" not in host.read_bytes(), "host executable only")
    subprocess.run([build / "yield16_ledger"], env=env, check=True, timeout=20)
    with tempfile.TemporaryDirectory(prefix="yield16-") as directory:
        root = Path(directory)
        raw, witness = invoke(root / "pair")
        opts = dict(witness, model=True)
        result = check(raw, **opts)
        need(result["yield"]["common_attempts"] == 46, "useful suffix")
        reject(raw, witness)
        reject(raw, dict(opts, pid=opts["pid"] + 1))
        reject(raw, dict(opts, start_ns=opts["end_ns"]))
        reject(b'{"pid":1,' + raw[1:], opts)
        reject(raw * 2, opts)
        reject(raw.rstrip(), opts)
        reject(raw + b"\n", opts)
        rejected = mutate(json.loads(raw), opts)
        invoke(root / "pair", code=2)
        invoke(root / "wrong-mode", code=2, mode="--isolated-pair")
        inconclusive, witness = invoke(root / "late", "ready", 3)
        reject(inconclusive, dict(witness, model=True))
        for fault in ("leak", "sync", "context", "flat", "hook", "reclaim"):
            invoke(root / fault, fault, 2)
        invoke(root / "bad-observer", code=2, reply=b"X")
        absent = subprocess.run([host, "--simulate", root / "no-channel"],
                                capture_output=True, timeout=8, env=env)
        need(absent.returncode == 2 and b"missing exit descriptor" in absent.stderr,
             "missing observer")
    print(f"YIELD16 CPU OK: 64 vs 63+1, 46 common, {rejected} field mutations refused, "
          "peer, identity, release, checkpoint and drain failures checked")


if __name__ == "__main__":
    main()
