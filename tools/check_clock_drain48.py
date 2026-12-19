"""Loopback-only DRAIN48 admission test for Linux with cgroup v2.

From a trusted checkout, as root on the isolated test machine, run

    unshare --net -- /usr/bin/python3 -IBS tools/check_clock_drain48.py

The process requires a fresh network namespace, iproute2 and nftables.
"""

import errno
import importlib.util
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

FRONT, BACKEND, ENGINE = ADDRESSES = ("127.0.0.2", "127.0.0.1", "127.0.0.3")
TABLE = "drainlab48"


def nft(*args, rules=None):
    return subprocess.check_output(
        ["/usr/sbin/nft", *args], input=rules, text=True, timeout=4
    ).strip()


def require_isolation():
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Run with python3 -IBS and assertions enabled")
    if os.geteuid() != 0 or os.path.samefile("/proc/self/ns/net", "/proc/1/ns/net"):
        raise SystemExit("Requires root in a separate network namespace")
    if socket.if_nameindex() != [(1, "lo")] or nft("list", "tables"):
        raise SystemExit("Requires a new loopback-only namespace without tables")


def load_filter():
    path = Path(__file__).resolve().with_name("clock_drain48.py")
    spec = importlib.util.spec_from_file_location("clock_drain48", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.filter48


def groups():
    paths = Path("/proc/self/cgroup").read_text().splitlines()
    (current,) = [
        line.removeprefix("0::/") for line in paths if line.startswith("0::/")
    ]
    own = "/".join(current.split("/")[:2])
    if own.count("/") != 1:
        raise RuntimeError("Need a level-two cgroup for the test process")
    for entry in Path("/sys/fs/cgroup/system.slice").iterdir():
        other = f"system.slice/{entry.name}"
        if other != own and re.fullmatch(
            r"[a-zA-Z][a-zA-Z0-9._@-]*\.service", entry.name
        ):
            return own, other
    raise RuntimeError("No second service cgroup available")


def connect(stack, address, allowed=True):
    client = stack.enter_context(socket.socket())
    client.settimeout(0.4)
    code = client.connect_ex((address, 30000))
    assert code == (0 if allowed else errno.ECONNREFUSED), (address, code, allowed)
    return client


def accept(stack, listener):
    peer = stack.enter_context(listener.accept()[0])
    peer.settimeout(0.5)
    return peer


def scenario(listeners, rules, reader, proxy, expire):
    with ExitStack() as stack:
        prior = {ip: connect(stack, ip) for ip in ADDRESSES}
        first = accept(stack, listeners[FRONT])
        queued = connect(stack, FRONT)
        nft("-c", "-f", "-", rules=rules)
        nft("-f", "-", rules=rules)
        raw = nft("list", "table", "ip", TABLE)
        assert raw.count("expires") == 3 and raw.count("reject with tcp reset") == 5

        allowed = {FRONT: False, BACKEND: reader, ENGINE: proxy}
        for ip, ok in allowed.items():
            connect(stack, ip, ok)

        # Send the first data only after the filter is active. The front has
        # one accepted connection and another still in the listener queue.
        for ip, client in [*prior.items(), (FRONT, queued)]:
            peer = first if client is prior[FRONT] else accept(stack, listeners[ip])
            client.sendall(b"late")
            assert peer.recv(4, socket.MSG_WAITALL) == b"late"
            peer.sendall(b"ok")
            assert client.recv(2, socket.MSG_WAITALL) == b"ok"
        for ip, ok in allowed.items():
            if ok:
                accept(stack, listeners[ip])

        if expire:
            time.sleep(1.35)
            assert "expires" not in nft("list", "table", "ip", TABLE)
        else:
            nft("delete", "table", "ip", TABLE)
        for ip in ADDRESSES:
            connect(stack, ip)
            accept(stack, listeners[ip])
        if expire:
            nft("delete", "table", "ip", TABLE)
        assert not nft("list", "tables")
        recovery = "TTL" if expire else "delete"
        print(
            f"PASS late data, queue and new SYN, reader={reader} proxy={proxy} return={recovery}"
        )


def main():
    require_isolation()
    filter48 = load_filter()
    own, other = groups()
    subprocess.run(["/usr/sbin/ip", "link", "set", "lo", "up"], check=True, timeout=4)
    with ExitStack() as stack:
        listeners = {}
        for ip in ADDRESSES:
            listener = stack.enter_context(socket.socket())
            listener.settimeout(0.5)
            listener.bind((ip, 30000))
            listener.listen(16)
            listeners[ip] = listener

        for reader, proxy in [(False, False), (True, False), (False, True)]:
            rules = filter48(
                TABLE,
                *ADDRESSES,
                [own if reader else other],
                own if proxy else other,
                1200,
            )
            scenario(listeners, rules, reader, proxy, expire=not (reader or proxy))


if __name__ == "__main__":
    main()
