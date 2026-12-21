"""Exercise the initial front parser with one synthetic connection on isolated Linux."""

import os
from pathlib import Path
import runpy
import socket
import subprocess


def observe(front, stage):
    raw = subprocess.check_output(
        ["ss", "-atnpeiOH", "sport", "=", ":30000"], text=True, timeout=2
    )
    row, = [line for line in raw.splitlines() if line.startswith("ESTAB")]
    fields = row.split()[5:]
    counts = tuple(
        sum(field.startswith(key + ":") for field in fields)
        for key in ("bytes_sent", "bytes_received", "bytes_acked")
    )
    try:
        recognized = len(front(raw, "127.0.0.1", os.getpid())) == 1
    except ValueError:
        recognized = False
    print(stage, counts, recognized)
    return counts, recognized


def transfer(src, dst, payload):
    src.sendall(payload)
    if dst.recv(len(payload), socket.MSG_WAITALL) != payload:
        raise RuntimeError("incomplete fixture transfer")


def main():
    if not __debug__ or socket.if_nameindex() != [(1, "lo")]:
        raise RuntimeError("use a disposable network namespace with only loopback")
    front = runpy.run_path(str(Path(__file__).resolve().parents[1] / "pair8/front.py"))["front"]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 30000))
        listener.listen(1)
        with socket.create_connection(listener.getsockname(), timeout=1) as client:
            with listener.accept()[0] as server:
                server.settimeout(1)
                assert not observe(front, "connected")[1]
                transfer(client, server, b"POST /fixture HTTP/1.1\r\nHost: local\r\nContent-Len")
                partial = observe(front, "partial")
                transfer(client, server, b"gth: 1\r\nExpect: 100-continue\r\n\r\n")
                complete = observe(front, "headers")
                assert partial == complete and not complete[1]
                transfer(server, client, b"HTTP/1.1 100 Continue\r\n\r\n")
                assert observe(front, "interim")[1]
                transfer(client, server, b"x")
                assert observe(front, "body")[1]


if __name__ == "__main__":
    main()
