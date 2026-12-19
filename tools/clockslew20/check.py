"""Measure receiver behaviour. Run only from run.sh, with no clock control."""

import contextlib
import json
import os
import pwd
import re
import signal
import socket
import struct
import subprocess as sp
import sys
import time
from pathlib import Path

DAEMON = "/test/usr/sbin/chronyd"
CLIENT = "/test/usr/bin/chronyc"
BASE = """port 0
cmdport 0
bindcmdaddress /tmp/a/cmd
pidfile /tmp/a/pid
leapsecmode slew
maxslewrate 2000
maxdrift 100
maxchange 1 0 0
maxupdateskew 100
rtcsync
logdir /tmp/a
log measurements refclocks tracking
"""


def command(*args):
    return (
        sp.check_output(
            [CLIENT, "-n", "-c", "-h", "/tmp/a/cmd", *args], timeout=3, text=True
        )
        .strip()
        .split(",")
    )


@contextlib.contextmanager
def receiver(source):
    Path("a").mkdir(mode=0o700)
    Path("test.conf").write_text(BASE + source + "\n")
    config = ["-f", "/tmp/test.conf"]
    parsed = sp.check_output([DAEMON, "-p", *config], text=True, timeout=3)
    assert not re.search(
        r"(?im)^(makestep|initstepslew|manual|pool|include|confdir|sourcedir|local)\b",
        parsed,
    )
    user = pwd.getpwuid(os.getuid()).pw_name
    args = [DAEMON, "-u", user, "-4", "-U", "-x", "-d", *config]
    with sp.Popen(args, stdout=sp.PIPE, stderr=sp.STDOUT, text=True) as proc:
        try:
            until = time.monotonic() + 2
            while not Path("a/cmd").is_socket():
                assert proc.poll() is None and time.monotonic() < until
                time.sleep(0.01)
            yield proc
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGCONT)
                proc.terminate()
            try:
                log = proc.communicate(timeout=3)[0]
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            assert "Disabled control of system clock" in log and proc.returncode == 0, (
                log
            )


def stop(proc):
    proc.send_signal(signal.SIGSTOP)
    child, status = os.waitpid(proc.pid, os.WUNTRACED)
    assert child == proc.pid and os.WIFSTOPPED(status)


def datagrams():
    # The upstream response is synthetic. Preserve the request nonce.
    def stamp(t):
        return int(t * 2**32) + (2208988800 << 32)

    rows = []
    source = (
        "server 127.0.0.1 port 16123 version 4 iburst minpoll 6 maxpoll 6 maxdelay 0.46"
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as srv:
        srv.bind(("127.0.0.1", 16123))
        srv.settimeout(6)
        with receiver(source) as proc:
            for i in range(4):
                req, addr = srv.recvfrom(600)
                start = time.monotonic()
                assert addr[0] == "127.0.0.1" and len(req) == 48
                assert req[:40] == bytes([35, 0, 6, 32]) + bytes(36) and any(req[40:])
                time.sleep(0.215)
                t = time.time() + 0.610
                dispersion = 0.55 if i == 2 else 0.003
                pkt = struct.pack(
                    "!BBBBII4sQQQQ",
                    36,
                    2,
                    6,
                    236,
                    64,
                    round(dispersion * 65536),
                    b"LAB1",
                    stamp(t - 2),
                    int.from_bytes(req[40:], "big"),
                    stamp(t),
                    stamp(t + 0.000002),
                )
                time.sleep(0.215)
                if i == 1:
                    stop(proc)
                assert srv.sendto(pkt, addr) == 48
                sent = time.monotonic() - start
                lower = sent
                if i == 1:
                    time.sleep(0.945)
                    lower = time.monotonic() - start
                    proc.send_signal(signal.SIGCONT)
                time.sleep(0.086)
                v = command("ntpdata", "127.0.0.1")
                assert len(v) >= 32 and v[-5] in ("Daemon", "Kernel")
                rows.append(
                    {
                        "send_s": sent,
                        "min_age_s": lower,
                        "rx": v[-5],
                        "good": int(v[-1]),
                        "offset_s": float(v[18]),
                        "peer_delay_s": float(v[19]),
                        "dispersion_s": float(v[14]),
                        "selection": command("sources")[1],
                    }
                )
    assert rows[1]["min_age_s"] > 1.3
    return {"header": req[:4].hex(), "measurements": rows}


def counters():
    f = Path("a/refclocks.log")
    lines = f.read_text().splitlines() if f.exists() else []
    return [
        sum(" LAB1 " in line and marker in line for line in lines)
        for marker in (" 0 N ", " - N ")
    ]


def wait_count(expected):
    until = time.monotonic() + 1.3
    last = None
    while time.monotonic() < until:
        now = time.monotonic()
        value = counters()
        if value == [2, 1]:
            last = now
        if value == expected:
            return last
        time.sleep(0.001)
    raise RuntimeError("unqualified sample timing")


def refclock(variant):
    profile, stage = variant.split("-")
    source = "refclock SOCK /tmp/a/meas refid LAB1 poll -1 filter 1 precision 0.008 delay 0.432 stratum 2"
    if profile != "original":
        source = "maxdistance 0.2259\n" + source
    if profile == "single":
        source += " maxsamples 1"
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
        receiver(source) as proc,
    ):

        def push():
            # Measurement midpoint precedes handoff by half the synthetic RTT.
            stamp = (time.time_ns() - 216000000) // 1000
            msg = struct.pack(
                "@qqdiiii",
                stamp // 1000000,
                stamp % 1000000,
                0.610,
                0,
                0,
                0,
                0x534F434B,
            )
            assert sock.sendto(msg, "/tmp/a/meas") == 40

        for i in (1, 2):
            push()
            last = wait_count([i, i])
        prev = command("tracking")
        if stage == "before":
            stop(proc)
            push()
        else:
            assert stage == "after"
            push()
            wait_count([3, 2])
            stop(proc)
        stopped = time.monotonic()
        span = stopped - last
        # Next timer is armed for 500 ms after the second filtered record.
        assert 0 < span < 0.09
        pre = counters()
        assert pre == ([2, 2] if stage == "before" else [3, 2])
        time.sleep(1.62)
        assert counters() == pre
        dwell = time.monotonic() - stopped
        proc.send_signal(signal.SIGCONT)
        time.sleep(0.71)
        post = command("tracking")
        return {
            "stop_bound_s": span,
            "paused_s": dwell,
            "pre": pre,
            "post": counters(),
            "first_ref": prev[0],
            "last_ref": post[0],
            "updated": post[3] != prev[3],
            "residual_s": float(post[4]),
            "selection": command("selectdata")[0],
            "root_dispersion_s": float(post[11]),
        }


if __name__ == "__main__":
    if not __debug__ or os.geteuid() == 0 or socket.if_nameindex() != [(1, "lo")]:
        raise SystemExit("use the isolated unprivileged launcher")
    assert (
        int(re.search(r"CapEff:\s*(\w+)", Path("/proc/self/status").read_text())[1], 16)
        == 0
    )
    case = sys.argv[1]
    result = datagrams() if case in ("ntp", "ntp-repeat") else refclock(case)
    print(json.dumps({"case": case, **result}, sort_keys=True, allow_nan=False))
