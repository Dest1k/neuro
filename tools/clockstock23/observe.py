"""Seven simulated NTP replies. Only under run.sh in a private loopback namespace."""

import json
import os
import runpy
import socket
import struct
import time
from pathlib import Path as P

assert os.geteuid() != 0 and socket.if_nameindex() == [(1, "lo")]
assert not int(
    next(
        v.split()[1]
        for v in P("/proc/self/status").read_text().splitlines()
        if v.startswith("CapEff:")
    ),
    16,
)
m = runpy.run_path("/base.py")


def n(t):
    return (t + 2208988800 * 10**9) * 2**32 // 10**9


with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.bind(("127.0.0.1", 16123))
    sock.settimeout(76)
    with m["receiver"](
        "server 127.0.0.1 port 16123 version 4 iburst minpoll 6 maxpoll 6 maxdelay 0.46"
    ):
        old = 0
        for i in range(7):
            data, src = sock.recvfrom(600)
            st = time.monotonic()
            assert (
                data[:40] == bytes([35, 0, 6, 32]) + bytes(36)
                and len(data) == 48
                and data[40:] != bytes(8)
            )
            gap = st - old if i else None
            old = st
            time.sleep(0.183)
            t = time.time_ns() + 685000000
            msg = struct.pack(
                "!BBBBII4sQQQQ",
                36,
                2,
                6,
                236,
                432,
                20,
                b"LAB1",
                n(t - 3 * 10**9),
                int.from_bytes(data[40:], "big"),
                n(t),
                n(t + 23000),
            )
            time.sleep(0.183)
            assert sock.sendto(msg, src) == 48
            time.sleep(0.15)
            parsed = m["command"]("sources")
            print("exchange", i, gap, parsed[1], flush=True)
            if i >= 2:
                obs = m["command"]("tracking")
                print(
                    json.dumps(
                        {
                            "n": i + 1,
                            "skew": obs[9],
                            "corr": obs[4],
                            "disp": obs[11],
                            "delay": obs[10],
                            "status": obs[13],
                        }
                    ),
                    flush=True,
                )
            if i == 3:
                time.sleep(5)
                print("dispersion after 5 s", m["command"]("tracking")[11], flush=True)
