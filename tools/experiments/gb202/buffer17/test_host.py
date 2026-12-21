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
host = build / "buffer17_host"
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
                env, BUFFER17_FAULT=fault, NEURO_BC_EXIT_FD=str(fd)), pass_fds=(fd,),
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
            need(bool(err) == (code == 2) and bool(out) == (code == 0), "unexpected output")
            return out, dict(pid=proc.pid, start_ns=start, end_ns=clock())


def encode(data):
    return json.dumps(data).encode() + b"\n"


def reject(raw, opts, label="invalid trace"):
    try:
        check(raw, **opts)
    except ValueError:
        return
    raise RuntimeError("accepted " + label)


def mutate(d, opts):
    changes = [
        ("width", 1), ("cut_index", 18), ("shape", [1536, 5120, 2048]),
        ("pid", True), ("schema", "neuro.buffer17.v2"),
        ("release.begin_ns", d["keep"]["end_ns"]), ("release.pending", 1),
        ("keep.samples.1.resident", False), ("release.samples.1.resident", True),
        ("release.samples.1.free_bytes", d["release"]["samples"][0]["free_bytes"]),
        ("release.samples.0.context", 444), ("release.samples.2.stream", 4),
        ("keep.samples.1.total_bytes", 9 << 30), ("release.samples.2.free_bytes", 0),
        ("keep.device_allocs", 7), ("keep.host_allocs", 1),
        ("release.device_allocs", 6), ("release.host_allocs", 0),
        ("release.host_allocs", True), ("keep.device_allocs", False),
    ]
    order = (
        "drained cancel_start cancel_end settled sampled",
        "resume resumed claim_start claim_end reserve18_start reserve18_end "
        "reserve19_start reserve19_end scan_start prepare18_start prepare18_end "
        "prepare19_start prepare19_end scan_end first finish_start first_settled",
    )
    for name in ("keep", "release"):
        row = d[name]
        for field, value in (
            ("pending", False), ("first_index", 17), ("blocked", 0), ("completed", 64),
            ("issued", 62), ("cancelled", False), ("reserved", 63), ("query_ns", 0),
            ("drained_ns", 1), ("ack_ns", row["drained_ns"] - 1),
            ("ack_ns", row["sampled_ns"] + 1), ("resume_ns", row["sampled_ns"] + 149_999_999),
            ("upload_ns", 1), ("upload_bytes", 1), ("device_alloc_ns", 1), ("host_alloc_ns", 1), ("host_alloc_ns", False),
            ("device_alloc_ns", 2**64), ("claim_start_ns", -1), ("scan_end_ns", True),
        ):
            changes.append((name + "." + field, value))
        for chain in order:
            marks = [k + "_ns" for k in chain.split()]
            for left, right in zip(marks, marks[1:]):
                changes.append((name + "." + right, row[left] - 1))
    for path, value in changes:
        obj = copy.deepcopy(d)
        parts = path.split(".")
        for part in parts[:-1]:
            obj = obj[int(part) if part.isdigit() else part]
        obj[parts[-1]] = value
        reject(encode(obj), opts, path)
    return len(changes)


def metrics(d, opts, result):
    for name in ("keep", "release"):
        row, m = d[name], result[name]
        need(m["common_attempts"] == 46 and m["common_ns"] == row["end_ns"] - row["resume_ns"],
             "useful suffix")
        need("retained" not in m and (m["device_allocs"], m["host_allocs"]) ==
             ((7, 1) if name == "release" else (0, 0)) and m["alloc_ns"] == 0,
             "host allocation model")
        need(m["held_ns"] >= 150_000_000 and m["first_ready_ns"] == row["first_ns"] - row["resume_ns"]
             and m["first_accounted_ns"] == row["first_settled_ns"] - row["resume_ns"],
             "pause or first result")
        need(m["cancel_ns"] == row["cancel_end_ns"] - row["cancel_start_ns"]
             and m["finish_ns"] == row["first_settled_ns"] - row["finish_start_ns"]
             and m["scan_ns"] == row["scan_end_ns"] - row["scan_start_ns"], "operation intervals")
        def elapsed(k):
            return row[k + "_end_ns"] - row[k + "_start_ns"]
        need(m["claim_reserves_ns"] == elapsed("claim") + elapsed("reserve18") + elapsed("reserve19")
             and m["prepare_ns"] == elapsed("prepare18") + elapsed("prepare19")
             and m["remaining_ns"] >= m["resume_ns"]
             and m["claim_reserves_ns"] + m["prepare_ns"] + m["alloc_ns"] + m["upload_ns"] + m["remaining_ns"]
             == m["first_ready_ns"], "overlapping recovery intervals")

    # The controller can acknowledge before or after the ledger checkpoint.
    # An unrelated free on the board does not imply a change of residency.
    varied = copy.deepcopy(d)
    varied["keep"]["ack_ns"] = varied["keep"]["drained_ns"]
    varied["release"]["ack_ns"] = varied["release"]["sampled_ns"]
    varied["keep"]["samples"][1]["free_bytes"] = varied["keep"]["samples"][0]["free_bytes"] + 1
    need(check(encode(varied), **opts)["keep"]["free_delta_bytes"] == 1, "board noise")


def contexts():
    # Parser fixtures only. Keep the CPU trace marked as such at all times.
    opts = dict(pid=4, start_ns=1, end_ns=500, loaded=50, finished=400, total_bytes=512,
                windows={"keep": (100, 160), "release": (300, 360)})

    def row(t, card, other=None):
        return encode([t, t+1, [card, other, None, None]])

    def measure(rows):
        return verifier["held_memory"](iter(rows), **opts)

    a, b = row(100, [4, 321]), row(159, [4, 322])
    c, d = row(300, [4, 246]), row(359, [4, 245])
    clear = row(420, None)
    expected = {"keep": dict(count=2, min_bytes=321, max_bytes=322),
                "release": dict(count=2, min_bytes=245, max_bytes=246)}
    need(measure([a, b, c, d, clear]) == expected, "held memory")
    need(measure([row(10, None), a, b, row(200, [4, 321]), c, d, clear]) == expected,
         "empty startup and resident gap")
    bad = (
        [row(60, None), a, b, c, d, clear], [row(50, None), a, b, c, d, clear],
        [a, b, c, d, row(399, None), clear], [a, b, c, d], [a, b, c, d, row(399, None)],
        [a, c, d, clear], [a, b, c, clear], [a, b, clear], [c, d, clear],
        [row(99, [4, 321]), b, c, d, clear], [a, b, c, row(360, [4, 245]), clear],
        [a, row(120, None), b, c, d, clear], [a, b, row(200, None), c, d, clear],
        [a, b, c, row(320, None), d, clear], [a, b, c, d, clear, row(450, [4, 321])],
        [a, row(120, [5, 321]), b, c, d, clear], [a, b, row(200, [5, 321]), c, d, clear],
        [a, b, c, row(320, [4, 321], [5, 321]), d, clear], [b, a, c, d, clear],
        [a, row(120, [4, 2**64-1]), b, c, d, clear], [a, b, c, row(320, [4, 513]), d, clear],
    )
    for index, rows in enumerate(bad):
        try:
            measure(rows)
        except ValueError:
            continue
        raise RuntimeError(f"accepted wrong context history {index}")


def main():
    contexts()
    need(not host.is_symlink() and b"BUFFER17_FAULT\x00" in host.read_bytes()
         and "NEURO_ENABLE_CUDA:BOOL=OFF" in (build / "CMakeCache.txt").read_text().splitlines()
         and b"--isolated-pair\x00" not in host.read_bytes(), "host executable only")
    subprocess.run([build / "buffer17_ledger"], env=env, check=True, timeout=20)
    with tempfile.TemporaryDirectory(prefix="buffer17-") as directory:
        root = Path(directory)
        raw, witness = invoke(root / "pair")
        opts = dict(witness, model=True)
        result = check(raw, **opts)
        metrics(json.loads(raw), opts, result)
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
        for key in ("ready", "ready2"):
            inconclusive, witness = invoke(root / ("late-" + key), key, 3)
            reject(inconclusive, dict(witness, model=True))
        for fault in ("leak", "sync", "context", "flat", "hook", "reclaim", "retain", "alloc"):
            invoke(root / fault, fault, 2)
        invoke(root / "bad-observer", code=2, reply=b"X")
        absent = subprocess.run([host, "--simulate", root / "no-channel"],
                                capture_output=True, timeout=8, env=env)
        need(absent.returncode == 2 and b"missing exit descriptor" in absent.stderr,
             "missing observer")
    print(f"BUFFER17 CPU OK, both 63+1, 46 common, {rejected} field mutations refused, "
          "peer, identity, release, checkpoint and drain failures checked")


if __name__ == "__main__":
    main()
