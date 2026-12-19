"""Loopback pool and a real private control pipe. Only run the offline links."""

import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def send_gate(channel, seq):
    duty, trim = (0, 1) if seq == 1 else (1000, 0)
    stamp = time.time_ns() // 1_000_000
    channel.write(f"NIF1 {stamp} {seq} {duty} {trim}\n".encode())
    channel.flush()


def release_exit(channel):
    # On Linux an empty SOCK_SEQPACKET record also reads as b"". Request
    # metadata but no ancillary buffer: a record sets MSG_CTRUNC, EOF does not.
    # No process identity is read. The worker enforces its own 300 ms limit.
    deadline = time.monotonic() + 0.300
    channel.settimeout(0.300)
    request = channel.recv(2)
    check(request == b"D", f"unexpected exit request: {request!r}")
    channel.settimeout(max(0, deadline - time.monotonic()))
    data, _, flags, _ = channel.recvmsg(2)
    check(not data and not flags, "missing writer EOF or extra exit packet")
    remaining = deadline - time.monotonic()
    check(remaining > 0, "observer release expired")
    channel.settimeout(remaining)
    check(channel.send(b"E") == 1, "exit release failed")


def serve(listener, proc, exit_sock):
    listener.settimeout(4)
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(3)
        with conn.makefile("rb") as reader:
            request = json.loads(reader.readline(4096))
            check(request["method"] == "mining.authorize", "authorization")
            job = {
                "job_id": "row53",
                "header": "a" * 152,
                "target": "000008" + "0" * 58,
                "cert_version": 3,
            }
            reply = {"id": request["id"], "result": True, "type": "v2"}
            notify = {"id": None, "method": "mining.notify", "params": job}
            conn.sendall(
                (json.dumps(reply) + "\n" + json.dumps(notify) + "\n").encode()
            )
            send_gate(proc.stdin, 1)
            released = False
            for seq in range(2, 102):
                if proc.poll() is not None:
                    break
                if select.select([exit_sock], [], [], 0)[0]:
                    release_exit(exit_sock)
                    released = True
                    break
                try:
                    send_gate(proc.stdin, seq)
                except BrokenPipeError:
                    proc.wait(timeout=1)
                    break
                if select.select([exit_sock], [], [], 0.08)[0]:
                    release_exit(exit_sock)
                    released = True
                    break
            if not released and proc.poll() is None:
                if select.select([exit_sock], [], [], 1)[0]:
                    release_exit(exit_sock)
                    released = True
            check(released, "missing D/E exit exchange")
            check(proc.wait(timeout=1) == 0, "offline process failed")
            check(not reader.read(1), "unexpected pool submission")


def trial(build, variant, flag, count):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        cfg = Path(tmp, "trial.json")
        cfg.write_text(
            json.dumps(
                {
                    "pool_host": "127.0.0.1",
                    "pool_port": listener.getsockname()[1],
                    "wallet": "synthetic",
                    "worker": "trial",
                    "backend": "cuda",
                    "rows": 1024,
                    "cols": 1024,
                    "journal": "trial.ledger",
                    "tls": False,
                }
            )
        )
        args = [
            str(build / (variant + "-offline")),
            "--config",
            str(cfg),
            "--compact",
            "--progress",
            "--inference-pipe",
            "--drain-events",
            "--drain-tiles",
            "d" * 32,
        ]
        if flag:
            args.append(flag)
        exit_sock, child_sock = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )
        exit_fd = child_sock.fileno()
        env = dict(
            os.environ,
            NEURO_MAX_ATTEMPTS=str(count),
            NEURO_MAX_SECONDS="9",
            CUDA_VISIBLE_DEVICES="",
            NEURO_BC_EXIT_FD=str(exit_fd),
        )
        env.pop("ROW53_DENSE", None)
        output_path = Path(tmp, "output.txt")
        proc = None
        try:
            check(exit_fd >= 3, "exit descriptor aliases stdio")
            exit_sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            with open(output_path, "wb") as output_file:
                proc = subprocess.Popen(
                    args,
                    cwd=tmp,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=output_file,
                    stderr=subprocess.STDOUT,
                    pass_fds=(exit_fd,),
                    close_fds=True,
                )
            child_sock.close()
            failed = False
            try:
                serve(listener, proc, exit_sock)
            except BaseException:
                failed = True
                raise
            finally:
                if proc.poll() is None:
                    proc.kill()
                if proc.stdin:
                    try:
                        proc.stdin.close()
                    except BrokenPipeError:
                        pass
                proc.wait()
                output = output_path.read_text(errors="replace")
                if proc.returncode or failed:
                    print(output, file=sys.stderr)
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
            exit_sock.close()
            child_sock.close()
        rows = [s.split() for s in output.splitlines()]
        (trace,) = [r for r in rows if r and r[0] == "ROW53"]
        measured = tuple(map(int, trace[1:]))
        series = (count + 63) // 64
        active = variant == "forecast"
        normal = series if active else count
        pending = count - count // 64 if active else 0
        events = 6 if flag == "--attempt-timing" else 0
        print(
            variant,
            flag or "plain",
            "attempts",
            count,
            "counters",
            measured,
            flush=True,
        )
        # A miss creates six event handles but omits the winner download (mark 5).
        marks = 5 if events else 0
        check(
            measured == (normal, pending, count, 1, events, marks),
            output,
        )
        (ack,) = [r for r in rows if r and r[0] == "NDRAIN2"]
        check(ack[1] == "1" and ack[-2:] == ["0", "d" * 32], output)
        check(
            f"попыток {count}, тайлов {count * 61440}, найдено 0, отправлено 0,"
            in output,
            output,
        )
        steps = [r for r in rows if r and r[0] == "NSTEP2"]
        for step in steps:
            issue = list(map(int, step[-4:]))
            check(len(step) == 22 and min(issue) >= 0 and sum(issue) > 0, output)
        samples = [(int(r[1]), int(r[2])) for r in steps]
        check(samples == ([(0, 1), (5, 1)] if events else []), output)


def check_exchange():
    for packets in [(), (b"X",), (b"DD",), (b"D", b"D"), (b"D", b""), (b"D",)]:
        observer, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with observer, peer:
            observer.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            for packet in packets:
                check(peer.send(packet) == len(packet), "incomplete test packet")
            peer.shutdown(socket.SHUT_WR)
            try:
                release_exit(observer)
            except RuntimeError:
                check(packets != (b"D",), "valid request rejected")
                check(not select.select([peer], [], [], 0)[0], "unexpected reply")
            else:
                check(packets == (b"D",), "invalid request accepted")
                check(peer.recv(2) == b"E", "wrong reply")
                check(not select.select([peer], [], [], 0)[0], "second reply")


if __name__ == "__main__":
    check_exchange()
    for mode, attempts in [("", 64), ("--proof-worker", 65), ("--attempt-timing", 258)]:
        for target in ("control", "forecast"):
            trial(Path(sys.argv[1]).resolve(), target, mode, attempts)
