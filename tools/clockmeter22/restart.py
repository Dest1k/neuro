"""Meter and receiver of its 64-byte frames restart inside one isolated fixture."""

import json
import os
import runpy
import socket
import time
from pathlib import Path

m = runpy.run_path("/meter.py")
stamp = m["stamp"]
row = m["PATHS"][0]
Meter = m["Meter"]
snapshot = m["snapshot"]
base = Path.cwd()


def provision(folder):
    folder.mkdir()
    os.chdir(folder)
    m["provision"]()
    os.chdir(base)
    return folder / "permit"


def rejected(path, chain):
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
        m["receiver"](m["PROFILE"]),
    ):
        for i, ns in enumerate((610_000_000, -610_000_000)):
            meter = Meter(path, stamp(), chain)
            time.sleep(0.53)
            p = m["fixture"](
                row,
                stamp().plus(-row["t4_ns"] - row["read_lag_ns"]),
                i + 30,
                ns,
                chain=chain,
            )
            try:
                meter.issue(p, stamp, lambda frame: m["send64"](sock, frame))
            except ValueError as exc:
                assert str(exc) == "no-wide" and meter.closed and not meter.sent
            else:
                raise AssertionError("wide on restart")
        assert snapshot()[0] == [0, 0]
        return snapshot()


def run_segment(path, name, center, chain):
    d = base / name
    try:
        if center is None:
            return rejected(path, chain)
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
            m["receiver"](m["PROFILE"]),
        ):
            meter = Meter(path, stamp(), chain)
            try:
                for i in range(4):
                    time.sleep(0.54)
                    p = m["fixture"](
                        row,
                        stamp().plus(-row["t4_ns"] - row["read_lag_ns"]),
                        i + 10,
                        center,
                        chain=chain,
                    )
                    meter.issue(p, stamp, lambda frame: m["send64"](sock, frame))
                    if i:
                        m["wait_count"]([i, i])
                state = snapshot()
                assert state[:3] == [[3, 3], "*", "Normal"]
                return state
            finally:
                meter.close()
    finally:
        (base / "a").rename(d)


def separate_process(fn):
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        try:
            result = fn()
            os.write(write, json.dumps(result).encode())
        except (OSError, ValueError, AssertionError, RuntimeError):
            import traceback

            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    os.close(write)
    data = os.read(read, 4096)
    os.close(read)
    assert os.waitpid(pid, 0) == (pid, 0)
    return json.loads(data)


def crash_after_sync(path):
    def interrupted(frame):
        assert len(frame) == 64 and path.read_bytes() == b"spent"
        os._exit(75)

    pid = os.fork()
    if pid == 0:
        meter = Meter(path, stamp())
        time.sleep(0.53)
        meter.issue(m["point"](row, 51, 610_000_000), stamp, interrupted)
        os._exit(1)
    assert os.waitpid(pid, 0) == (pid, 75 << 8)


first = m["CHAIN"]
second = ("next-boot", "next-meter", "next-client", "next-relay", "lab-source")
path = provision(base / "normal")
out = {"case": "restart"}
out["first"] = separate_process(lambda: run_segment(path, "one", 610_000_000, first))
assert path.read_bytes() == b"spent"
out["restart_blocked"] = separate_process(
    lambda: run_segment(path, "two", None, second)
)
# Independent narrow-only qualification, not evidence of convergence.
out["narrow_control"] = separate_process(
    lambda: run_segment(path, "three", -12_000_000, second)
)
other = provision(base / "ambiguous")
crash_after_sync(other)
out["crash_blocked"] = separate_process(
    lambda: run_segment(other, "four", None, second)
)
assert other.read_bytes() == b"spent"
print(json.dumps(out))
