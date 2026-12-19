"""One-use connection experiment. Anonymous Unix socket pairs only, no listeners.

Run from the checkout with python -B -m tools.clock_public50. The source,
name check, permission and delays are synthetic. No live time or access control.
"""

import csv
import json
import secrets
import select
import socket
import struct
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from tools.clock_bound31 import NS, probe_pair

MS = 1_000_000
RTT = 460 * MS
BRIDGE = 1290 * MS
EDGE = 1200 * MS
EPOCH = 2_208_988_800 * NS
PROFILE = bytes.fromhex("23000620") + bytes(36)
PREFIX = b"NTC6\x01\x23"
# Dummy SOCKS conversation on an unnamed stream. No destination is dialled.
CONNECT = b"\x05\x01\x00\x01" + bytes(6)
READY = b"\x05\x00\x00\x01" + bytes(6)
MODES = ("cold", "hello", "ready")


class Reject(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Reject(reason)


def stamp():
    return (
        time.time_ns(),
        time.monotonic_ns(),
        time.clock_gettime_ns(time.CLOCK_BOOTTIME),
    )


def elapsed(start, now):
    wall, mono, boot = [t - s for s, t in zip(start, now, strict=True)]
    require(
        min(wall, mono, boot) >= 0
        and abs(boot - mono) < MS
        and abs(wall - mono) < 3 * MS,
        "clock",
    )
    return max(wall, mono, boot)


def remaining(begin, accepted, now, reserve=0):
    left = BRIDGE - elapsed(begin, now)
    if accepted is not None:
        left = min(left, EDGE - elapsed(accepted, now))
    require(left > reserve, "expired")
    return left


class Admission:
    def __init__(self):
        self.last = None
        self.seen = {}

    def take(self, nonce, now):
        require(len(nonce) == 8 and any(nonce), "nonce")
        require(self.last is None or now - self.last >= 2 * NS, "spacing")
        require(
            nonce not in self.seen or now - self.seen[nonce] >= 2400 * NS, "duplicate"
        )
        self.last = self.seen[nonce] = now


@dataclass(frozen=True)
class Case:
    hello_ns: int
    connect_ns: int
    forward_ns: int
    return_ns: int
    offset_ns: int
    wait_ns: int = 0


def pause_ns(ns):
    if ns:
        time.sleep(ns / NS)


def fixed(ns):
    return ((ns + EPOCH) << 32) // NS


def reply(nonce, received, sent):
    data = bytearray(48)
    data[:2] = b"\x24\x02"
    struct.pack_into("!iI", data, 4, 600, 26)
    data[24:32] = nonce
    struct.pack_into("!QQ", data, 32, fixed(received), fixed(sent))
    return bytes(data)


def validate(data, nonce, age, wall):
    require(len(data) == 48 and data[0] == 36 and 1 <= data[1] <= 14, "header")
    require(data[24:32] == nonce, "echo")
    delay, dispersion = struct.unpack_from("!iI", data, 4)
    rx, tx = struct.unpack_from("!QQ", data, 32)
    require(delay >= 0 and delay + 2 * dispersion < 131072, "root")
    require(0 < rx <= tx and (tx - rx) * NS <= age << 32, "order")
    require(abs((tx * NS >> 32) - EPOCH - wall) <= 15 * NS, "source-age")
    return {
        "n2": rx,
        "n3": tx,
        "delay": delay,
        "disp": dispersion,
        "stratum": data[1],
        "li": 0,
        "ver": 4,
        "nonce_ok": True,
    }


class Exchange:
    """Serial fixture. Each acquisition consumes its stream even on failure."""

    def __init__(self, mode, case, admissions, fault=""):
        require(mode in MODES, "mode")
        self.mode, self.case, self.fault = mode, case, fault
        self.bridge, self.edge = admissions
        self.marks = {}
        self.source_sends = 0
        self.accepted = None

    def mark(self, name):
        t = stamp()
        self.marks[name] = t[1] - self.begin[1]
        remaining(self.begin, self.accepted, t)
        return t

    def arm(self, sock):
        sock.settimeout(remaining(self.begin, self.accepted, stamp()) / NS)

    def transfer(self, sender, receiver, payload):
        self.arm(sender)
        sender.sendall(payload)
        parts = bytearray()
        while len(parts) < len(payload):
            self.arm(receiver)
            chunk = receiver.recv(len(payload) - len(parts))
            require(chunk, "short")
            parts.extend(chunk)
        return bytes(parts)

    def hello(self):
        require(
            self.transfer(self.client, self.server, b"\x05\x01\x00") == b"\x05\x01\x00",
            "hello",
        )
        pause_ns(self.case.hello_ns)
        require(
            self.transfer(self.server, self.client, b"\x05\x00") == b"\x05\x00",
            "method",
        )
        self.mark("hello")

    def connect(self):
        require(self.transfer(self.client, self.server, CONNECT) == CONNECT, "connect")
        self.accepted = self.mark("accept")
        pause_ns(self.case.connect_ns)
        answer = b"\x05\x01" if self.fault == "connect" else READY
        require(
            self.transfer(self.server, self.client, answer) == READY, "connect-response"
        )
        self.mark("ready")

    def quiet(self):
        require(
            not select.select([self.client, self.server], [], [], 0)[0],
            "early-data-or-eof",
        )

    def acquire(self, row, checks):
        require(not self.marks, "spent")
        with ExitStack() as stack:
            self.begin = stamp()
            self.marks["begin"] = 0
            require(self.fault != "before-open", "permission")

            def pair(kind):
                return tuple(
                    stack.enter_context(s)
                    for s in socket.socketpair(socket.AF_UNIX, kind)
                )

            self.client, self.server = pair(socket.SOCK_STREAM)
            vm, bridge = pair(socket.SOCK_DGRAM)
            upstream, source = pair(socket.SOCK_DGRAM)
            vm.setsockopt(socket.SOL_SOCKET, 35, 1)  # Linux SO_TIMESTAMPNS
            self.mark("stream")
            if self.mode != "cold":
                self.hello()
            if self.mode == "ready":
                self.connect()
            if self.fault == "early":
                self.server.sendall(b"x")
            elif self.fault == "eof":
                self.server.shutdown(socket.SHUT_WR)
            pause_ns(self.case.wait_ns)
            self.quiet()
            ready_check = self.mark("budget_check")
            remaining(self.begin, self.accepted, ready_check, reserve=RTT)
            require(self.fault != "revoked", "permission")
            nonce = secrets.token_bytes(8)
            require(any(nonce), "nonce")
            request = PROFILE + nonce
            self.arm(vm)
            row["send"] = self.mark("send")
            checks["sent"] = vm.send(request) == 48
            row["posted"] = stamp()
            self.arm(bridge)
            packet = bridge.recv(49)
            require(checks["sent"] and packet == request, "profile")
            self.bridge.take(nonce, time.monotonic_ns())
            ingress = self.mark("ingress")
            if self.mode == "cold":
                self.hello()
            if self.mode != "ready":
                self.connect()
            self.quiet()
            frame = self.transfer(self.client, self.server, PREFIX + packet[40:])
            require(
                len(frame) == 14 and frame[:6] == PREFIX and frame[6:] == nonce, "frame"
            )
            self.quiet()
            self.mark("frame")
            # No DNS, UDP or network in this fixture. Model the per-frame decision.
            require(self.fault != "name", "name")
            self.mark("name")
            self.edge.take(nonce, time.monotonic_ns())
            require(self.fault != "before-source", "permission")
            self.arm(upstream)
            require(upstream.send(PROFILE + frame[6:]) == 48, "source-send")
            self.source_sends += 1
            self.mark("source_send")
            pause_ns(self.case.forward_ns)
            self.arm(source)
            require(source.recv(49) == request, "source-request")
            t2 = self.mark("source_receive")[0] + self.case.offset_ns
            if self.fault == "long-span":
                t2 -= 30 * MS
            answer = reply(nonce, t2, time.time_ns() + self.case.offset_ns)
            self.arm(source)
            require(source.send(answer) == 48, "source-reply")
            self.mark("source_reply")
            pause_ns(self.case.return_ns)
            self.arm(upstream)
            answer = upstream.recv(49)
            self.mark("edge_receive")
            validate(
                answer, nonce, time.monotonic_ns() - self.accepted[1], time.time_ns()
            )
            require(self.fault != "after-source", "permission")
            if self.fault == "short":
                answer = answer[:-1]
            elif self.fault == "extra":
                answer += b"x"
            self.arm(self.server)
            self.server.sendall(answer)
            self.server.shutdown(socket.SHUT_WR)
            self.mark("edge_write")
            self.arm(self.client)
            data = self.client.recv(49)
            self.arm(self.client)
            require(len(data) == 48 and not self.client.recv(1), "reply-size")
            self.mark("eof")
            validate(data, nonce, time.monotonic_ns() - ingress[1], time.time_ns())
            require(self.fault != "before-delivery", "permission")
            self.arm(bridge)
            require(bridge.send(data) == 48, "bridge-send")
            self.mark("delivery")
            left = 1250 * MS - elapsed(row["posted"], stamp())
            require(left > 0, "vm-timeout")
            vm.settimeout(min(left, remaining(self.begin, self.accepted, stamp())) / NS)
            data, anc, flags, _ = vm.recvmsg(49, socket.CMSG_SPACE(16))
            row["read"] = self.mark("read")
            require(elapsed(row["posted"], row["read"]) < 1250 * MS, "vm-timeout")
            checks["received"] = True
            times = [
                d for level, kind, d in anc if level == socket.SOL_SOCKET and kind == 35
            ]
            require(not flags and len(times) == 1 and len(times[0]) == 16, "timestamp")
            sec, ns = struct.unpack("=qq", times[0])
            require(0 <= ns < NS, "nanoseconds")
            row["t4"] = sec * NS + ns
            row.update(
                validate(data, nonce, row["t4"] - row["send"][0], row["read"][0])
            )


def series(mode, cases):
    admissions = Admission(), Admission()
    probes = [Exchange(mode, case, admissions) for case in cases]
    rows = []

    def store(index, audit):
        x = probes[index - 1]
        rows.append(
            {
                "index": index,
                "marks_ns": x.marks,
                "source_sends": x.source_sends,
                "audit": audit,
            }
        )

    try:
        probe_pair(lambda r, c: probes[len(rows)].acquire(r, c), store, time.sleep)
    except AssertionError as exc:
        if str(exc) != "clock bound":
            raise
    return rows


def main():
    path = Path(__file__).resolve().parents[1] / "docs/gb202-clockfirst35-20261219.csv"
    with path.open(encoding="utf-8") as f:
        stages = [
            (
                int(r["bridge_connect_begin_ns"]) - int(r["bridge_tcp_end_ns"]),
                int(r["bridge_connect_ready_ns"]) - int(r["bridge_connect_begin_ns"]),
            )
            for r in csv.DictReader(f)
        ]
    for name, forward, back, offset, wait in [
        ("reference", 100, 175, 740, 0),
        ("stress", 130, 248, 842, 0),
        ("held", 130, 248, 842, 200),
    ]:
        cases = [
            Case(h, c, forward * MS, back * MS, offset * MS, wait * MS)
            for h, c in stages
        ]
        order = ("ready",) if name == "held" else MODES + MODES[::-1]
        for trial, mode in enumerate(order, 1):
            result = series(mode, cases)
            print(
                json.dumps(
                    {"profile": name, "trial": trial, "mode": mode, "rows": result}
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
