"""Inject diagnostic offsets directly so a meter rejection cannot hide a client bug."""

import json
import runpy
import socket
import struct
import time
from pathlib import Path

m = runpy.run_path("/meter.py")
row = m["PATHS"][0]
stamp = m["stamp"]


def check(sock, sign, magnitude):
    # A separate valid probe of the same sign. The data frame is the only variable.
    time.sleep(0.555)
    p = m["point"](row, 11, sign * 230_000_000)
    probe = m["encode"](p, m["measure"](p, stamp()), 1)
    assert m["send64"](sock, probe) == 64
    time.sleep(0.535)
    p = m["point"](row, 12, sign * int(magnitude))
    z = m["measure"](p, stamp())
    data = bytearray(m["encode"](p, z, 2))
    struct.pack_into("@d", data, 16, sign * magnitude / 10**9)
    assert m["send64"](sock, data) == 64
    expected = magnitude > 227_000_001
    if expected:
        m["wait_count"]([1, 1])
    else:
        time.sleep(0.58)
    state = m["snapshot"]()
    assert state[0] == ([1, 1] if expected else [0, 0]) and state[1] != "*", state
    return [sign * magnitude, state[0]]


results = []
for sign in (1, -1):
    for ns in (227_000_000, 227_000_000.5, 227_000_001, 227_000_002):
        d = Path(str(len(results)))
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
            m["receiver"](m["PROFILE"]),
        ):
            results.append(check(sock, sign, ns))
        Path("a").rename(d)
print(json.dumps({"case": "limits", "input_ns_counts": results}))
