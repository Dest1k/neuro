"""CLOCKFRESH21 isolated synthetic receipt and selection checks."""

import json
import os
import runpy
import signal
import socket
import struct
import sys
import time
from pathlib import Path

assert __debug__ and os.geteuid() != 0 and socket.if_nameindex() == [(1, "lo")]
assert (
    int(
        next(
            x.split()[1]
            for x in Path("/proc/self/status").read_text().splitlines()
            if x.startswith("CapEff:")
        ),
        16,
    )
    == 0
)
base = runpy.run_path("/base.py")
receiver, command, counters = [base[k] for k in ("receiver", "command", "counters")]
profile = "refclock SOCK /tmp/a/meas refid LAB1 poll -1 filter 1 precision 0.008 delay 0.432 stratum 2"
MS = 1000000


def frame(
    kind=2,
    offset=0.610,
    span=432 * MS,
    reserve=8 * MS,
    lag=0,
    rt=0,
    boot=0,
    mono=0,
    leap=0,
):
    age = span + lag + MS
    ticks = time.monotonic_ns() - age + mono
    start = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - age + boot
    mid = (time.time_ns() - age + span // 2 + rt) // 1000
    return struct.pack(
        "@qqdiiiiqqII",
        mid // 1000000,
        mid % 1000000,
        offset,
        0,
        leap,
        kind,
        0x534F434B,
        start,
        ticks,
        span,
        reserve,
    )


def snap():
    v = command("tracking")
    return [
        counters(),
        command("sources")[1],
        v[-1],
        float(v[4]),
        float(v[11]),
        command("sourcestats")[1],
    ]


last_tx_end = 0


def send(msg):
    global last_tx_end
    last_tx_end = time.monotonic()
    assert sock.sendto(msg, "/tmp/a/meas") == len(msg)


def deliver(offset=0.005):
    # Consecutive synthetic exchanges must not overlap even across timer boundaries.
    time.sleep(max(0, last_tx_end + 0.444 - time.monotonic()))
    send(frame(offset=offset))


def wait_line(expected):
    limit = time.monotonic() + 1.1
    last = None
    while time.monotonic() < limit:
        now = time.monotonic()
        val = counters()
        if val == expected:
            return last
        if val == [expected[0], expected[1] - 1]:
            last = now
        time.sleep(0.002)
    raise AssertionError((expected, snap()))


def train(n, start=0, offset=0.005):
    for j in range(start + 1, start + n + 1):
        deliver(offset)
        mark = wait_line([j, j])
    return mark


def selected(expected=0.005):
    r = snap()
    assert (
        r[1:3] == ["*", "Normal"] and abs(r[3] - expected) < 0.0001 and r[4] < 0.025
    ), r
    return r


def closed(expected):
    r = snap()
    assert (
        r[0] == expected
        and r[1] != "*"
        and r[2] == "Not synchronised"
        and int(r[-1]) == 0
    ), r
    return r


def anchor(offset=0.005):
    time.sleep(0.56)
    assert Path("a/meas").is_socket()
    send(frame(kind=1, offset=offset))
    time.sleep(0.53)


def stopped():
    daemon.send_signal(signal.SIGSTOP)
    pid, s = os.waitpid(daemon.pid, os.WUNTRACED)
    assert pid == daemon.pid and os.WIFSTOPPED(s)


def lose_and_recover(stage):
    original = 0.005 if stage == "selected" else 0.610
    anchor(original)
    n = 4 if stage == "selected" else 2
    last = train(n, offset=original)
    if n == 4:
        selected()
    if stage == "before":
        assert time.monotonic() - last_tx_end > 0.433
    if stage in ("after", "brief"):
        deliver(original)
        wait_line([3, 2])
    stopped()
    stopped_at = time.monotonic()
    assert last and 0 < stopped_at - last < 0.090
    if stage == "before":
        send(frame(offset=original))
    pre = counters()
    assert pre == ([3, 2] if stage in ("after", "brief") else [n, n])
    time.sleep(0.71 if stage == "brief" else 1.62)
    assert pre == counters()
    duration = time.monotonic() - stopped_at
    daemon.send_signal(signal.SIGCONT)
    time.sleep(0.10)
    state = closed(pre)
    # A valid frame without a new probe may not restart qualification.
    time.sleep(0.47)
    send(frame(offset=0.005))
    time.sleep(0.58)
    closed(pre)
    send(frame(kind=1, offset=0.005))
    time.sleep(0.52)
    recovery = []
    for j in (1, 2, 3, 4):
        deliver()
        wait_line([pre[0] + j, pre[1] + j])
        recovery.append(snap()[1])
        if j < 3:
            assert recovery[-1] != "*"
        else:
            selected()
    return {
        "input_s": original,
        "before": pre,
        "stop_bound_ms": 1000 * (stopped_at - last),
        "paused_s": duration,
        "after": state[:3],
        "unanchored_blocked": True,
        "recovered": recovery,
    }


def valid(offset, n, cadence=0):
    anchor(offset)
    sequence = []
    for i in range(n):
        train(1, i, offset)
        v = snap()
        if i >= 2:
            selected(offset)
        else:
            assert v[1] != "*"
        sequence.append(v[1])
        if cadence and i < n - 1:
            time.sleep(cadence)
            if i >= 2:
                selected(offset)
    return {
        "offset_s": offset,
        "sequence": sequence,
        "final": selected(offset),
        "extra_wait_s": cadence,
    }


def rejects():
    bad = [
        ("age", {"lag": 800 * MS}),
        ("wide", {"reserve": 550 * MS}),
        ("nan", {"offset": float("nan")}),
        ("infinite", {"offset": float("inf")}),
        ("offset+", {"offset": 0.78}),
        ("offset-", {"offset": -0.78}),
        ("direction-unknown", {"offset": 0.120}),
        ("future", {"lag": -10 * MS}),
        ("clocks", {"rt": 5 * MS}),
        ("suspend", {"boot": -3 * MS}),
        ("span", {"span": 433 * MS}),
        ("leap", {"leap": 1}),
        ("unbounded", {"reserve": 0}),
        ("frame", {"kind": 7}),
        ("legacy", {}),
        ("trailing", {}),
        ("reuse", {}),
        ("delta", {"offset": -0.61}),
    ]
    results = []
    for name, kwargs in bad:
        time.sleep(0.52)
        a = frame(kind=1)
        send(a)
        time.sleep(0.52)
        if name == "age":
            time.sleep(0.85)  # Keep the deliberately old frame after the probe.
        z = frame(**kwargs)
        if name == "legacy":
            z = z[:40]
        if name == "trailing":
            z += b"x"
        if name == "reuse":
            z = a[:24] + struct.pack("@iiii", 0, 0, 2, 0x534F434B) + a[40:]
        send(z)
        time.sleep(0.06)
        closed([0, 0])
        results.append(name)
    # Only reject these cases if a valid pair still works afterwards.
    anchor()
    train(3)
    return {"rejected": results, "after": selected()}


def narrow():
    anchor(0.61)
    train(3, offset=0.61)
    first = selected(0.61)
    deliver(0.61)
    time.sleep(0.58)
    closed([3, 3])
    send(frame(kind=1, offset=0.61))
    time.sleep(0.53)
    deliver(0.61)
    time.sleep(0.56)
    closed([3, 3])
    send(frame(kind=1, offset=0.005))
    time.sleep(0.53)
    train(3, 3)
    ok = selected()
    deliver(0.024)
    time.sleep(0.1)
    closed([6, 6])
    return {
        "initial": first,
        "wide_repeat_rejected": True,
        "wide_reanchor_rejected": True,
        "fresh": ok,
        "steady_251ms_rejected": True,
    }


def late_at_filter():
    # Raw age about 843 ms. Next filter timeout adds about 495 ms.
    anchor()
    last = train(2)
    assert last and time.monotonic() - last < 0.070
    time.sleep(max(0, last + 0.535 - time.monotonic()))
    send(frame(offset=0.005, lag=410 * MS))
    wait_line([3, 2])
    time.sleep(0.61)
    return {"closed": closed([3, 2])}


def silence():
    anchor()
    train(4)
    selected()
    time.sleep(4.21)
    lost = closed([4, 4])
    deliver()
    time.sleep(0.57)
    closed([4, 4])
    send(frame(kind=1, offset=0.005))
    time.sleep(0.535)
    train(3, 4)
    return {"lost": lost[:3], "new": selected()}


def nonoverlap():
    anchor()
    first = frame(offset=0.005)
    send(first)
    wait_line([1, 1])
    send(first)
    time.sleep(0.08)
    return {"closed": closed([1, 1])}


def boundaries():
    for d in (0.023, -0.023):
        anchor()
        train(1, 0 if d > 0 else 1)
        deliver(d)
        time.sleep(0.12)
        closed([1, 1] if d > 0 else [2, 2])
    anchor()
    train(4, 2, offset=0.022)
    return {"boundary_rejected": True, "inside": selected(0.022)}


case = sys.argv[1]
with (
    socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
    receiver(profile) as daemon,
):
    if case in ("before", "after", "selected", "brief"):
        out = lose_and_recover(case)
    elif case == "positive":
        out = valid(0.61, 3)
    elif case == "negative":
        out = valid(-0.61, 3)
    elif case == "steady":
        out = valid(0.005, 24)
    elif case == "spaced":
        out = valid(-0.005, 6, 2.1)
    elif case == "reject":
        out = rejects()
    elif case == "narrow":
        out = narrow()
    elif case == "silence":
        out = silence()
    elif case == "overlap":
        out = nonoverlap()
    elif case == "limits":
        out = boundaries()
    elif case == "age-filter":
        out = late_at_filter()
    else:
        raise ValueError(case)
print(json.dumps(dict(case=case, **out), allow_nan=False))
