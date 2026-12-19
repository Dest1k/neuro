"""Synthetic-only CLOCKMETER22. Times are integer nanoseconds, offset = source - guest."""

import fcntl
import json
import os
import runpy
import socket
import stat
import struct
import time
from dataclasses import dataclass
from pathlib import Path

NS = 10**9
MS = 10**6
EPOCH = 2208988800 * NS
TICK = 2**32
MARGIN = 227_000_001
LIMIT = 250 * MS
PROFILE = "refclock SOCK /tmp/a/meas refid LAB1 poll -1 filter 1 precision 0.008 delay 0.432 stratum 2"
WIRE = struct.Struct("@qqdiiiiqqII")
PROBE = 1
DATA = 2
# Identifiers stand for one guest boot, one receiver, the constrained relay and a pinned source.
CHAIN = ("lab-boot", "lab-meter", "lab-client", "lab-relay", "lab-source")
PATHS = json.loads(Path("/path.json").read_bytes())["diagnostic"]
base = runpy.run_path("/base.py")
command, receiver, counters, wait_count = (
    base[k] for k in ("command", "receiver", "counters", "wait_count")
)
assert (
    __debug__
    and WIRE.size == 64
    and os.geteuid() != 0
    and socket.if_nameindex() == [(1, "lo")]
)
assert not int(
    next(
        v.split()[1]
        for v in Path("/proc/self/status").read_text().splitlines()
        if v.startswith("CapEff:")
    ),
    16,
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


@dataclass(frozen=True)
class Stamp:
    real: int
    mono: int
    boot: int

    def plus(self, ns):
        return Stamp(self.real + ns, self.mono + ns, self.boot + ns)


def stamp():
    m = time.monotonic_ns()
    return Stamp(time.time_ns(), m, time.clock_gettime_ns(time.CLOCK_BOOTTIME))


def elapsed(a, b):
    for t in (a, b):
        require(0 < t.mono <= t.boot and t.real > 0, "clock")
    dm = b.mono - a.mono
    db = b.boot - a.boot
    dr = b.real - a.real
    require(
        min(dm, db, dr) >= 0 and abs(db - dm) < MS and abs(dr - dm) < 3 * MS,
        "discontinuity",
    )
    return max(dm, db)


@dataclass(frozen=True)
class Sample:
    chain: tuple
    tx: Stamp
    late: int
    rx: Stamp
    tail: int
    request: bytes
    reply: bytes


@dataclass(frozen=True)
class Estimate:
    low: int
    high: int
    low2: int
    high2: int
    center: int
    span: int
    reserve: int
    mapping: int

    def fits(self):
        return (
            -LIMIT < self.low <= self.high < LIMIT
            and -2 * LIMIT < self.low2 <= self.high2 < 2 * LIMIT
        )

    def narrow(self):
        return self.fits() and abs(self.center) + MARGIN < LIMIT

    def initial(self):
        sign = 1 if self.center > 0 else -1
        return (
            MARGIN < abs(self.center) <= NS - MARGIN
            and 0 < sign * self.low <= NS
            and 0 < sign * self.high <= NS
            and 0 < sign * self.low2 <= 2 * NS
            and 0 < sign * self.high2 <= 2 * NS
        )


def measure(p, now, chain=CHAIN):
    require(p.chain == chain, "identity")
    req, ans = p.request, p.reply
    require(
        len(req) == len(ans) == 48
        and req[:40] == b"\x23" + bytes(39)
        and req[40:] != bytes(8)
        and req[40:] == ans[24:32],
        "nonce",
    )
    require(ans[0] == 0x24 and 1 <= ans[1] < 16, "header")
    delay, disp = struct.unpack_from("!iI", ans, 4)
    require(delay >= 0, "root-delay")
    require(0 < p.late < 100 * MS and 0 < p.tail < 100 * MS, "brackets")
    require(
        elapsed(p.tx, p.rx) + p.tail < 1300 * MS
        and elapsed(p.rx, now) >= p.tail
        and elapsed(p.tx, now) < 1200 * MS,
        "age",
    )
    a, b = p.tx.real, p.tx.real + p.late
    c, d = p.rx.real, p.rx.real + p.tail
    n2, n3 = struct.unpack_from("!QQ", ans, 32)
    require(0 < n2 <= n3 and (n3 - n2) * NS <= (d - a) * TICK and b < c, "order")
    x = n2 * NS // TICK - EPOCH
    y = (n3 * NS + TICK - 1) // TICK - EPOCH
    require(0 < x <= y and y - x <= d - a, "order")
    # CLOCKSTEADY1, round both ends outward. Keep the four-stamp bounds doubled.
    e = 3 * MS + ((delay + 2 * disp) * NS + 131071) // 131072
    lo, hi = y - d - e - 1, x - a + e + 1
    ol, oh = x + y - b - d - 2 * e - 2, x + y - a - c + 2 * e + 2
    require(lo <= hi and ol <= oh, "interval")
    # 1 us for the native timeval. Include both endpoint brackets for continuity.
    reserve = e + (p.late + p.tail + 1) // 2 + 1000 + 1
    require(reserve <= 8 * MS and 0 < d - a <= 432 * MS, "wire-budget")
    center = (x + y - a - d) // 2
    require(
        max(abs(lo - center), abs(hi - center)) * 2 <= (d - a) + 2 * reserve
        and max(abs(ol - 2 * center), abs(oh - 2 * center)) <= 2 * reserve,
        "enclosure",
    )
    return Estimate(
        lo, hi, ol, oh, center, d - a, reserve, (x + y - p.tx.mono - p.rx.mono) // 2
    )


def encode(p, z, kind):
    us = (p.tx.real + z.span // 2) // 1000
    return WIRE.pack(
        us // MS,
        us % MS,
        z.center / NS,
        0,
        0,
        kind,
        0x534F434B,
        p.tx.boot,
        p.tx.mono,
        z.span,
        z.reserve,
    )


def link(prev, p, z, now):
    if prev is None:
        return
    tx, last = prev
    require(min(p.tx.boot - tx.boot, p.tx.mono - tx.mono) > last.span, "overlap")
    require(elapsed(tx, now) < 2400 * NS, "anchor-age")
    require(
        abs(z.mapping - last.mapping) + z.reserve + last.reserve < 345 * MS,
        "anchor-map",
    )


class Meter:
    """One bounded qualification. A pre-existing single-use fixture is never recreated here."""

    def __init__(self, path, start, chain=CHAIN):
        self.chain, self.start = chain, start
        self.last = None
        self.seen = set()
        self.closed = False
        self.sent = 0
        self.fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            s = os.fstat(self.fd)
            require(
                s.st_uid == os.geteuid()
                and stat.S_ISREG(s.st_mode)
                and stat.S_IMODE(s.st_mode) == 0o600
                and s.st_nlink == 1,
                "ownership",
            )
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.state = os.read(self.fd, 32)
            require(self.state in (b"armed", b"spent"), "invalid-state")
        except BaseException:
            os.close(self.fd)
            raise

    def close(self):
        if not self.closed:
            self.closed = True
            os.close(self.fd)

    def issue(self, p, clock, write):
        try:
            require(not self.closed and self.sent < 4, "closed")
            require(elapsed(self.start, p.tx) > 0, "generation")
            now = clock()
            z = measure(p, now, self.chain)
            require(p.request[40:] not in self.seen, "replay")
            self.seen.add(p.request[40:])
            link(self.last, p, z, now)
            if self.sent == 0:
                self.wide = not z.narrow()
                if self.wide:
                    require(z.initial() and self.state == b"armed", "no-wide")
                    self.sign = z.center > 0
                # Consume the initial permission before even the first probe leaves.
                if self.state == b"armed":
                    require(os.pwrite(self.fd, b"spent", 0) == 5, "write")
                    os.fsync(self.fd)
                    require(os.pread(self.fd, 32, 0) == b"spent", "journal")
                    self.state = b"spent"
            if self.wide:
                require(z.initial() and (z.center > 0) == self.sign, "initial")
            else:
                require(z.narrow(), "steady")
            frame = encode(p, z, PROBE if self.sent == 0 else DATA)
            last = clock()
            require(
                elapsed(now, last) < MS and elapsed(self.start, last) < 90 * NS,
                "qualification",
            )
            require(elapsed(p.tx, last) < 1200 * MS, "expired")
            link(self.last, p, z, last)
            require(write(frame) == 64, "delivery")
            self.sent += 1
            self.last = (p.tx, z)
            return z
        except BaseException:
            self.close()
            raise


def fixture(row, tx, nonce, center=None, shift=0, chain=CHAIN):
    """Synthesize the original timing or a controlled center, preserving path and server time."""
    span = row["t4_ns"]
    x, y = row["t2_floor_ns"], row["t3_floor_ns"]
    if center is not None:
        x = center + (span - (y - x) + 1) // 2
        y = x + row["t3_floor_ns"] - row["t2_floor_ns"]

    # Set the fractional stamps strictly inside their nanosecond bins.
    def ntp(n):
        return ((tx.real + n - shift + EPOCH) * TICK + NS - 1) // NS

    req = b"\x23" + bytes(39) + nonce.to_bytes(8, "big")
    ans = bytearray(48)
    struct.pack_into(
        "!BBxxiI",
        ans,
        0,
        0x24,
        row["source_stratum"],
        row["root_delay_units"],
        row["root_dispersion_units"],
    )
    ans[24:32] = req[40:]
    struct.pack_into("!QQ", ans, 32, ntp(x), ntp(y))
    return Sample(chain, tx, row["t1_latest_ns"], tx.plus(span), 1, req, bytes(ans))


def provision():
    # Harness only. Simulate an existing, separately granted lab permission exactly once.
    fd = os.open("permit", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        assert os.write(fd, b"armed") == 5
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot():
    return [
        counters(),
        command("sources")[1],
        command("tracking")[-1],
        int(command("sourcestats")[1]),
    ]


def point(row, nonce, center):
    return fixture(row, stamp().plus(-row["t4_ns"] - row["read_lag_ns"]), nonce, center)


def send64(sock, frame):
    return sock.sendto(frame, "/tmp/a/meas")
