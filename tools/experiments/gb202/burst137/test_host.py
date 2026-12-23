# SPDX-License-Identifier: MIT
"""Exercise the BURST137 CPU model with a synthetic BCEXIT7 observer."""
import json
import os
from pathlib import Path
import runpy
import socket
import struct
import subprocess
import sys
import tempfile
import time


# Both arms use the retained-buffer path, including the same resume at 18.
base = runpy.run_path(str(Path(__file__).resolve().parents[1] / "buffer17/verify.py"))
need = base["need"]
env = dict(PATH=os.environ["PATH"], CUDA_VISIBLE_DEVICES="", RAYON_NUM_THREADS="2")
clock = time.monotonic_ns


def invoke(host, path, widths, *, fault="", code=0, reply=b"E"):
    watch, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with watch, child:
        watch.settimeout(8)
        fd = child.fileno()
        start = clock()
        with subprocess.Popen([host, "--simulate", path, *map(str, widths)],
                              env=dict(env, BUFFER17_FAULT=fault, NEURO_BC_EXIT_FD=str(fd)),
                              pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            child.close()
            message = watch.recv(2)
            if code in (0, 3) or reply != b"E":
                need(message == b"D" and watch.recv(2) == b"", "expected one D and EOF")
                need(proc.poll() is None, "exited before BCEXIT7 release")
                watch.sendall(reply)
            else:
                need(message == b"", "retired despite failure")
            out, err = proc.communicate(timeout=8)
            need(proc.returncode == code, (widths, fault, proc.returncode, err))
            need(bool(out) == (code == 0) and bool(err) == (code == 2), "unexpected output")
            return out, proc.pid, start, clock()


def check_trace(widths, raw, pid, start, end):
    verify = runpy.run_path(str(Path(__file__).with_name("verify.py")))["check"]
    opts = dict(widths=widths, pid=pid, start_ns=start, end_ns=end, model=True)
    report = verify(raw, **opts)
    need(report["first"]["local_th_s"] is report["second"]["local_th_s"] is None,
         "host timing is not hardware throughput")
    for field, value in (("timed_batches", 0), ("timed_ns", 1), ("timed_completed", 31),
                         ("scan_wall_ns", 2**63), ("width", True), ("pending", False)):
        altered = json.loads(raw)
        altered["second"][field] = value
        try:
            verify(json.dumps(altered).encode() + b"\n", **opts)
        except ValueError:
            continue
        raise AssertionError(field)


def checkpoint(path):
    # Inspect the disposable model's counters directly. Reopening the ledger
    # through MinerLedger would perform recovery and change the observation.
    raw = path.read_bytes()
    need(raw[:8] == b"NMLEDG01" and struct.unpack_from("<I", raw, 8)[0] == len(raw) - 44,
         "invalid checkpoint frame")
    return raw[12:-32]


def check_ledger(path, fault=""):
    template = checkpoint(path / "template")
    first, second = (checkpoint(path / name) for name in ("first", "second"))
    # Scope, ledger root, connection, series counters and job fingerprint
    # precede the open-series count in all three checkpoints.
    prefix_end = 5 + struct.unpack_from("<I", template, 1)[0] + 32 + 20 + 40
    need(template[0] == 1 and template[1:prefix_end] == first[1:prefix_end]
         == second[1:prefix_end], "different job or seed")
    if not fault:
        need(first == second, "width changed terminal ledger")
    if fault != "ready":
        # FOLD26 stores page count, then seven disjoint outcome counters.
        need(first[0] == 4 and struct.unpack("<I7Q", first[-60:]) == (0, 63, 0, 1, 0, 0, 0, 0),
             "expected 63 misses and one excluded cancellation")
    if fault:
        # Inconclusive exits preserve the open series before it folds. This
        # lets us check the actual cancelled position on each side.
        partial = first if fault == "ready" else second
        if fault == "ready":
            need(second == template, "started the other arm after an inconclusive hold")
        slot = struct.Struct("<6BQI")
        states = [(1, 3)] * 17 + [(1, 4)] + [(0, 1)] * 46
        need(partial[0] == 1 and list(slot.iter_unpack(partial[-64 * slot.size:]))
             == [(*state, 0, 0, 0, 0, 0, 0) for state in states], "wrong cancelled prefix")


def main():
    build = Path(sys.argv[1]).resolve(strict=True)
    host = build / "burst137_host"
    need(not host.is_symlink() and "NEURO_ENABLE_CUDA:BOOL=OFF" in
         (build / "CMakeCache.txt").read_text().splitlines(), "host build required")
    image = host.read_bytes()
    need(b"BUFFER17_FAULT\0" in image and b"--isolated-pair\0" not in image, "host model only")
    with tempfile.TemporaryDirectory(prefix="burst137-") as directory:
        root = Path(directory).resolve()
        # Without a channel only a valid pair should reach the observer check.
        for widths in ((1, 1), (2, 2), (2, 4), (0, 1), (1, 3), (32, 1), (1, -1), ("2x", 1), (1, 4)):
            path = root / "no-channel"
            run = subprocess.run([host, "--simulate", path, *map(str, widths)], env=env,
                                 capture_output=True, timeout=8)
            expected = (b"missing exit descriptor" if widths == (1, 4) else
                        b"one reference width required" if widths in ((1, 1), (2, 2), (2, 4))
                        else b"width")
            need(run.returncode == 2 and not run.stdout and not path.exists()
                 and run.stderr.strip() == b"burst137: " + expected,
                 ("width validation must precede BCEXIT7", widths, run.stderr))
        for width in (2, 4, 8, 16):
            for widths in ((1, width), (width, 1)):
                path = root / f"{widths[0]}-{widths[1]}"
                check_trace(widths, *invoke(host, path, widths))
                check_ledger(path)
        invoke(host, root / "1-2", (1, 2), code=2)
        for fault in ("ready", "ready2"):
            invoke(host, root / fault, (16, 1), fault=fault, code=3)
            check_ledger(root / fault, fault)
        for fault in ("sync", "retain", "reclaim"):
            invoke(host, root / fault, (1, 16), fault=fault, code=2)
        invoke(host, root / "bad-release", (1, 8), code=2, reply=b"X")
    print("BURST137 CPU OK, 8 ordered pairs, 32 timed completions per arm, "
          "retention, cancellation, ledger and BCEXIT7 checked")


if __name__ == "__main__":
    main()
