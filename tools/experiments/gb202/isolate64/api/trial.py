"""CLOCKAPI4. Guest only. The system bus witness runs in another process."""

import asyncio
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path


def guest_only():
    if not (
        __debug__
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode
        and Path("/etc/sol-isolate2").read_text().strip() == "TCG_ONLY"
        and "clockapi4=lab" in Path("/proc/cmdline").read_text().split()
        and Path("/sys/class/dmi/id/sys_vendor").read_text().strip() == "QEMU"
        and os.listdir("/sys/class/net") == ["lo"]
    ):
        raise SystemExit("private guest required")
    caps = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
    )
    assert int(caps["CapBnd"], 16) & (1 << 25) == 0


def observe(phase):
    os.write(3, (phase + "\n").encode())
    assert Path("/run/permit").read_text().strip() == phase


violations = []
unix = "/run/server-control/control.sock"
listen = ("127.0.0.1", 38001)
upstream = ("127.0.0.1", 38003)


def audit(name, args):
    blocked = name in (
        "subprocess.Popen",
        "os.exec",
        "os.system",
        "os.posix_spawn",
        "os.fork",
    )
    if name in ("socket.connect", "socket.bind"):
        blocked = args[1] not in (listen, upstream, unix)
    if name == "socket.getaddrinfo":
        blocked = args[0] != "127.0.0.1"
    if name == "open" and isinstance(args[0], (bytes, str)):
        blocked = os.fsdecode(args[0]).startswith(
            ("/run/dbus", "/run/systemd", "/dev/nvidia")
        )
    if blocked:
        violations.append(name)
        raise PermissionError(name)


def stream(label):
    body = (
        b"".join(
            b'data: {"choices":[{"delta":{"content":"'
            + label
            + str(i).encode()
            + b'"}}]}\n\n'
            for i in range(64)
        )
        + b"data: [DONE]\n\n"
    )
    return (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )


async def post(token, label):
    reader, writer = await asyncio.open_connection(*listen)
    body = json.dumps(
        {
            "model": "fixture-model",
            "stream": True,
            "max_tokens": 64,
            "messages": [{"role": "user", "content": label}],
        }
    ).encode()
    writer.write(
        b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer "
        + token
        + b"\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )
    await writer.drain()
    reply = await reader.read()
    writer.close()
    await writer.wait_closed()
    return reply


async def run():
    from server_control import cli, daemon
    from server_control import coordinator as co
    from server_control import inference_proxy as proxy

    assert proxy.LISTEN == listen and proxy.UPSTREAM == upstream
    assert daemon.SOCKET_PATH == cli.SOCKET_PATH == Path(unix)
    for folder in (
        daemon.POWER_PATH.parent,
        daemon.STATE_PATH.parent,
        daemon.SOCKET_PATH.parent,
    ):
        folder.mkdir(parents=True)
    daemon.POWER_PATH.write_text('{"power_commissioned":true}')
    token = os.urandom(24).hex().encode()
    proxy.KEY_PATH.write_bytes(token)
    proxy.KEY_PATH.chmod(0o600)
    marker = daemon.SOCKET_PATH.parent / "srbmod-gpu.active"
    assert not marker.exists() and not daemon.STATE_PATH.exists()

    class ObservedMiner(co.SimMiner):
        # The cold start hook alone misses resume of a paused process.
        def resume(self, generation, cancel):
            starts.append(time.monotonic())
            result = super().resume(generation, cancel)
            if result:
                running.set()
            return result

    miner, engine = ObservedMiner(), co.SimEngine()
    engine.running = engine.ready = True
    c = co.Coordinator(
        daemon.STATE_PATH, co.PowerView(daemon.POWER_PATH), miner, engine
    )
    actions, forwarded, rendered, exceptions = [], [], [], []
    drop = False
    retry_at = threading.Event()
    release_reply = threading.Event()
    starts = []
    running = threading.Event()
    stop, failed = threading.Event(), threading.Event()

    class Witness(daemon._handler(c, False)):
        def _body(self):
            raw, data = super()._body()
            self.req = data.get("request_id")
            return raw, data

        def _send(self, status, payload):
            nonlocal drop
            actions.append((self.path, self.req, payload, time.monotonic()))
            if self.path == "/release" and drop:
                drop = False
                self.close_connection = True
                return
            if (
                self.path == "/release"
                and payload.get("missing")
                and not retry_at.is_set()
            ):
                retry_at.set()
                if not release_reply.wait(4):
                    failed.set()
            super()._send(status, payload)

    async def await_start():
        assert await asyncio.to_thread(running.wait, 20)
        running.clear()
        with c.resume_done:
            assert c.resume_done.wait_for(lambda: c.resume_cancel is None, 3)
            assert c.srb_state == "running" and miner.busy() and not miner.paused()

    async def stub(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            route = head.split()[1].decode()
            fields = dict(
                line.lower().split(b":", 1) for line in head.split(b"\r\n")[1:] if line
            )
            assert b"authorization" not in fields
            body = json.loads(await reader.readexactly(int(fields[b"content-length"])))
            name = body["messages"][0]["content"]
            assert body["cache_salt"] and body["priority"] == 0
            if route == proxy.RENDER_PATH:
                rendered.append((name, body["cache_salt"]))
                data = b'{"token_ids":[7,9]}'
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(data)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + data
                )
            else:
                assert route == proxy.CHAT_PATH and name in ("delegated", "paused")
                assert rendered[-1] == (name, body["cache_salt"])
                assert body["kv_transfer_params"]["prompt_token_ids"] == [7, 9]
                assert [a[0] for a in actions[-2:]] == ["/reserve", "/admit"]
                rid = actions[-1][1]
                assert rid and all(
                    a[1] == rid and a[2]["forward"] is True for a in actions[-2:]
                )
                delegated = name == "delegated"
                assert marker.is_file() == delegated
                with c.lock:
                    assert (
                        list(c.requests) == [rid]
                        and c.requests[rid]["state"] == "active"
                    )
                    assert miner.busy() and miner.paused() != delegated
                    assert c.srb_state == ("running" if delegated else "paused")
                    engine.idle = False
                forwarded.append(name)
                raw = stream(name.encode())
                writer.write(raw[:512])
                await writer.drain()
                await asyncio.to_thread(observe, name)
                with c.lock:
                    assert (
                        c.requests[rid]["state"] == "active" and c.idle_deadline is None
                    )
                    assert miner.paused() != delegated
                    engine.idle = True
                writer.write(raw[512:])
            await writer.drain()
        except Exception as exc:
            exceptions.append(exc)
            raise
        finally:
            writer.close()
            await writer.wait_closed()

    async def check_stream(name):
        got = await post(token, name)
        assert not exceptions and got == stream(name.encode())
        print(
            "DELIVERY",
            name,
            "bytes",
            len(got),
            "sha256",
            hashlib.sha256(got).hexdigest(),
        )

    async def serve():
        nonlocal drop
        profiles = proxy.ProfileStore(
            proxy.KEY_PATH, proxy.PROFILE_PATH, legacy_loader=proxy.load_key
        )
        gateway = proxy.InferenceGateway(
            profiles, proxy.ensure_pepper(proxy.PEPPER_PATH)
        )
        recovery = await proxy.control_request(cli.call, "recover")
        assert recovery["inhibit"] is False
        assert (await proxy.control_request(cli.call, "start-miner"))["armed"]
        initial_deadline = c.idle_deadline
        ticker.start()
        async with (
            await asyncio.start_server(stub, *upstream),
            await asyncio.start_server(gateway.handle, *listen),
        ):
            assert (await post(b"invalid", "invalid")).split()[1] == b"401"
            assert not rendered and not forwarded and len(actions) == 3
            await await_start()
            assert starts[0] >= initial_deadline
            print("BOOT ready recovered armed invalid=401 started=1")
            marker.touch()
            calls = len(miner.calls)
            await check_stream("delegated")
            assert (
                len(miner.calls) == calls
                and not c.requests
                and not gateway.pending_completions
            )
            assert actions[-1][0] == "/release" and actions[-1][2] == {"ok": True}
            assert actions[-1][1] == actions[-2][1]
            marker.unlink()
            drop = True
            await check_stream("paused")
            assert [x[0] for x in miner.calls[calls:]] == ["pause"]
            assert actions[-1][0] == "/release" and actions[-1][2] == {"ok": True}
            rid = actions[-1][1]
            assert actions[-2][1] == rid and gateway.pending_completions == {
                rid: "release"
            }
            assert not c.requests and miner.paused()
            deadline = c.idle_deadline
            retry = gateway.completion_retry
            assert await asyncio.to_thread(retry_at.wait, 4)
            try:
                assert (await post(token, "blocked")).split()[1] == b"503"
                assert len(rendered) == 2 and len(forwarded) == 2
            finally:
                release_reply.set()
            await asyncio.wait_for(retry, 4)
            assert actions[-1][:3] == ("/release", rid, {"ok": True, "missing": True})
            assert not gateway.pending_completions and gateway.completion_retry is None
            delta = actions[-1][3] - actions[-2][3]
            assert delta >= 1 and c.idle_deadline == deadline
            print(
                "RETRY lost_ack=1 blocked=503 retry_ms",
                round(delta * 1000),
                "pending=0",
            )
            await asyncio.to_thread(observe, "settled")
            await await_start()
            assert (
                len(starts) == 2 and starts[-1] >= deadline and c.miner_generation == 2
            )
            elapsed = starts[-1] - deadline + co.IDLE_SECONDS
            print("RETURN idle_ms", round(elapsed * 1000), "generation=2")
            miner.pause_ok = miner.stop_ok = False
            denied = await post(token, "unsafe")
            assert denied.split()[1] == b"503" and c.stop_failed and c.miner_resume_hold
            assert [a[0] for a in actions[-2:]] == ["/reserve", "/release"]
            assert actions[-2][2]["error"] == "miner_pause_unconfirmed"
            assert not c.requests and not gateway.pending_completions
            assert [x[0] for x in miner.calls[-2:]] == ["pause", "quiesce"]
            assert forwarded == ["delegated", "paused"] and [
                x[0] for x in rendered
            ] == forwarded + ["unsafe"]
            miner.stop_ok = True
            assert (await proxy.control_request(cli.call, "stop-miner"))["stopped"]
            assert not miner.busy() and not c.stop_failed and not c.mining_enabled
            print(
                "DENY pause=0 quiesce=0 status=503 renders=3 generations=2 clean_stop=1"
            )

    server = daemon.ThreadingUnixStreamServer(unix, Witness)
    server.daemon_threads = True
    listener = threading.Thread(target=server.serve_forever, daemon=True)
    ticker = threading.Thread(
        target=daemon._tick_loop, args=(c, stop, failed.set), daemon=True
    )
    listener.start()
    try:
        boot = await asyncio.to_thread(
            cli.call, "POST", "/boot", b'{"boot_id":"fixture"}'
        )
        assert boot and c.engine_state == "ready"
        await serve()
    finally:
        stop.set()
        release_reply.set()
        if ticker.ident is not None:
            ticker.join(3)
        server.shutdown()
        server.server_close()
        listener.join(3)
        c.close()
    assert not (
        ticker.is_alive()
        or listener.is_alive()
        or failed.is_set()
        or exceptions
        or violations
    )
    print("CONTROL", ",".join(a[0].lstrip("/") for a in actions))
    print("AUDIT forbidden=0 CAP_SYS_TIME=0")


if __name__ == "__main__":
    guest_only()
    sys.addaudithook(audit)
    sys.path.insert(0, "/app")
    asyncio.run(asyncio.wait_for(run(), 75))
