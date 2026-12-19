"""Loopback pool and a real private control pipe. Only run the offline links."""

import json
import os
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


def serve(listener, proc):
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
            for seq in range(2, 102):
                if proc.poll() is not None:
                    break
                try:
                    send_gate(proc.stdin, seq)
                    proc.wait(timeout=0.08)
                except subprocess.TimeoutExpired:
                    continue
                except BrokenPipeError:
                    proc.wait(timeout=1)
                break
            check(proc.poll() == 0, "offline process failed")
            check(not reader.read(1), "unexpected pool submission")


def trial(build, variant, flag, count, dense=False):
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
                    "rows": 1024 if dense else 1536,
                    "cols": 1024 if dense else 5120,
                    "journal": "trial.ledger",
                    "tls": False,
                }
            )
        )
        args = [
            str(build / (variant + "-offline")),
            "--config",
            str(cfg),
            "--progress",
            "--inference-pipe",
            "--drain-events",
            "--drain-tiles",
            "d" * 32,
        ]
        if flag:
            args.append(flag)
        env = dict(
            os.environ,
            NEURO_MAX_ATTEMPTS=str(count),
            NEURO_MAX_SECONDS="9",
            CUDA_VISIBLE_DEVICES="",
        )
        env.pop("ROW53_DENSE", None)
        if dense:
            env["ROW53_DENSE"] = "1"
        with subprocess.Popen(
            args,
            cwd=tmp,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as proc:
            try:
                serve(listener, proc)
            finally:
                if proc.poll() is None:
                    proc.kill()
                output = proc.stdout.read().decode()
                if proc.wait():
                    print(output, file=sys.stderr)
        rows = [s.split() for s in output.splitlines()]
        (trace,) = [r for r in rows if r and r[0] == "ROW53"]
        measured = tuple(map(int, trace[1:]))
        series = (count + 63) // 64
        active = variant == "forecast" and not dense
        normal = series if active else count
        pending = count - count // 64 if active else 0
        events = 6 if flag == "--attempt-timing" else 0
        print(
            variant,
            "dense" if dense else flag or "plain",
            "attempts",
            count,
            "counters",
            measured,
            flush=True,
        )
        # A miss creates six event handles but omits the winner download (mark 5).
        marks = 5 if events else 0
        compact_calls = 0 if dense else count
        check(
            measured == (normal, pending, compact_calls, int(not dense), events, marks),
            output,
        )
        (ack,) = [r for r in rows if r and r[0] == "NDRAIN2"]
        check(ack[1] == "1" and ack[-2:] == ["0", "d" * 32], output)
        check(
            f"попыток {count}, тайлов {count * (8192 if dense else 61440)}, найдено 0, отправлено 0,"
            in output,
            output,
        )
        steps = [r for r in rows if r and r[0] == "NSTEP2"]
        for step in steps:
            issue = list(map(int, step[-4:]))
            check(len(step) == 22 and min(issue) >= 0 and sum(issue) > 0, output)
        samples = [(int(r[1]), int(r[2])) for r in steps]
        check(samples == ([(0, 1), (5, 1)] if events else []), output)


if __name__ == "__main__":
    for mode, attempts in [("", 64), ("--proof-worker", 65), ("--attempt-timing", 258)]:
        for target in ("control", "forecast"):
            trial(Path(sys.argv[1]).resolve(), target, mode, attempts)
    for target in ("control", "forecast"):
        trial(Path(sys.argv[1]).resolve(), target, "", 3, dense=True)
