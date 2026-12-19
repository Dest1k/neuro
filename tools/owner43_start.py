"""Loopback-only cold-start and independent release experiment. No site controls."""

import asyncio
import errno
import hashlib
import importlib.util
import multiprocessing
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

LOOP = "127.0.0.1"
BOUNDARY = "67c2a6a3f24e1cf88559471c828abbc1971d62ad06a54d36096f7ca2b45ea0f8"
BASE = "6dcc4fb53758463ba651740b847db722f3592a93d0e989bc37c447f3308df71c"
CTX = multiprocessing.get_context("spawn")


def load_replay():
    path = Path(__file__).with_name("admission41_replay.py")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == BASE
    spec = importlib.util.spec_from_file_location("admission41", path)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    return replay


def now():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def release(path):
    # Race with one rename ready -> closed. Retire ready first, then closed.
    for state in ("ready", "closed"):
        try:
            (path / state).rename(path / "spent")
            return
        except FileNotFoundError:
            pass
    assert (path / "spent").is_file()


def watchdog(path, pipe):
    # Separate process. No callbacks to the operator or the gateway.
    start = now()
    with (path / "ready").open("x") as fp:
        fp.write(str(start + 625_000_000))
    pipe.send(start)
    pipe.close()
    while now() < start + 525_000_000:
        time.sleep(0.005)
    release(path)


def arm_timer(path):
    receive, send = CTX.Pipe(duplex=False)
    timer = CTX.Process(target=watchdog, args=(path, send))
    timer.start()
    send.close()
    with receive:
        assert receive.poll(3)
        start = receive.recv()
    assert timer.is_alive()
    assert int((path / "ready").read_text()) == start + 625_000_000
    return timer, start


def finish(process):
    process.join(3)
    assert process.exitcode == 0
    process.close()


def cutoff(path, start):
    assert now() < start + 350_000_000
    (path / "ready").rename(path / "closed")


async def cold_start(g, store, backend, control, guard, port):
    # A probe on an occupied listener must have zero coordinator effects.
    gateway = g.InferenceGateway(store, secrets.token_bytes(32), control, backend)
    gateway.maintenance = guard
    server = await asyncio.start_server(
        gateway.handle, LOOP, port, reuse_address=False, start_serving=False
    )
    try:
        assert not server.is_serving() and not guard.closed()
        result = await g.control_request(control, "recover")
        if result != {"inhibit": False}:
            raise RuntimeError("unconfirmed recovery")
        await server.start_serving()
        return server
    except BaseException:
        server.close()
        await server.wait_closed()
        raise


def coordinator(source, root):
    # Reuse the installed coordinator with simulated devices and temporary state.
    pins = {
        "coordinator": "7faead6e0beddb5dd69a30c0f75d1c119edeac4b7f02bf16dd4f66261cd895b6",
        "power": "b1ca94b9bd022bf9c74e140b5a4ed071dfe77b2802441e2b41040e00bf37cad4",
    }
    for name, digest in pins.items():
        data = (source / (name + ".py")).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"unverified source: {name}")
        (root / "server_control" / (name + ".py")).write_bytes(data)
    co = importlib.import_module("server_control.coordinator")
    co.GATE_LOG = root / "synthetic.log"
    power = root / "power.json"
    power.write_text('{"power_commissioned":true}')
    engine = co.SimEngine()
    engine.running = engine.ready = engine.idle = True
    c = co.Coordinator(root / "state.json", co.PowerView(power), co.SimMiner(), engine)
    c.mark_engine("ready")
    return c


async def run(replay, g, root, c):
    key = secrets.token_hex(32).encode()
    store = g.ProfileStore.from_legacy_key(key)
    profile = store.resolve(key, LOOP)
    calls, routes = [], []
    ready = True

    class Guard(replay.Trial):
        def __init__(self):
            super().__init__(g)
            # Private generation for each instance. No inherited cutoff on restart.
            self.path = Path(tempfile.mkdtemp(dir=root))

        def closed(self):
            try:
                expiry = int((self.path / "closed").read_text())
            except FileNotFoundError:
                return False
            if now() >= expiry:
                self.uncertain = True
                self.proof = None
                return False
            return True

    def control(method, path, body, timeout):
        assert (method, path) == ("POST", "/recover")
        calls.append(path)
        return c.recover() if ready else {}

    async def engine(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            assert (
                replay.PROOF.lower() not in head.lower()
                and b"authorization:" not in head.lower()
            )
            await reader.readexactly(g.request_length(head))
            routes.append(g.request_route(head)[1])
            writer.write(g.http_response(200, {"ok": True}))
            await writer.drain()
        finally:
            await g.close_writer(writer)

    async def request(path, status, token=key, proof=None, connection=None):
        reader, writer = connection or await asyncio.open_connection(LOOP, port)
        writer.write(b"".join(replay.request(token, path, proof)))
        await writer.drain()
        reply = await reader.read()
        await g.close_writer(writer)
        assert reply.startswith(f"HTTP/1.1 {status} ".encode())
        assert reply.count(b"HTTP/1.1 ") == 1
        if status == 200:
            assert reply.endswith(b'{"ok":true}')

    async def start(guard, port=0):
        return await cold_start(g, store, target, control, guard, port)

    async with await asyncio.start_server(engine, LOOP, 0) as backend:
        target = LOOP, backend.sockets[0].getsockname()[1]
        one = Guard()
        async with await start(one) as live:
            port = live.sockets[0].getsockname()[1]
            await request(replay.TOKENIZE, 200)
            assert c.authorize_forward("running")["forward"]
            assert c.reserve("waiting")["forward"]
            try:
                await start(Guard(), port)
            except OSError as err:
                assert err.errno == errno.EADDRINUSE
            else:
                raise AssertionError("duplicate listener")
            assert calls == ["/recover"]
            state = c.status()
            assert (
                state["active"] == ["running"]
                and state["queued"] == ["waiting"]
                and not state["unknown"]
            )
            assert c.authorize_forward("waiting")["http"] == 200
            assert c.release("running")["ok"] and c.release("waiting")["ok"]
            print("duplicate active/queued/unknown 1/1/0, admit 200, release ok")
            await request(replay.TOKENIZE, 200)
            print("single listener, duplicate recover delta=0, original 200/200")
            previous = await asyncio.open_connection(LOOP, port)
            upload, send = await asyncio.open_connection(LOOP, port)
            head, body = replay.request(key, replay.TOKENIZE, expect=True)
            send.write(head)
            assert (
                await upload.readuntil(b"\r\n\r\n") == b"HTTP/1.1 100 Continue\r\n\r\n"
            )
            timer, start_ns = arm_timer(one.path)
            try:
                cutoff(one.path, start_ns)
                assert len(one.users) == 1
                await request(replay.TOKENIZE, 503, connection=previous)
                await request(replay.TOKENIZE, 503)
                for path in replay.CHECKS:
                    await request(path, 401, token=None)
                    await request(path, 503)
                    proof = one.issue(profile, path)
                    await request(path, 200, proof=proof)
                    await request(path, 503, proof=proof)
                assert routes == [replay.TOKENIZE] * 2 + list(replay.CHECKS)
                send.write(body)
                await send.drain()
                assert (await upload.read()).startswith(b"HTTP/1.1 200 ")
                await g.close_writer(send)
                await asyncio.sleep(0)
                assert not one.users and not one.probes and not one.uncertain
                assert now() < start_ns + 525_000_000 and one.closed()
            finally:
                release(one.path)
            await request(replay.TOKENIZE, 200)
            assert not (one.path / "ready").exists()
            finish(timer)
            assert not one.closed()
            print(
                "old and local 503, continued 200, two checks 401/503/200/503, early return 200"
            )

        ready = False
        try:
            await start(Guard())
        except RuntimeError as err:
            assert str(err) == "unconfirmed recovery"
        else:
            raise AssertionError("missing recovery did not stop startup")
        ready = True
        assert calls == ["/recover"] * 2
        print("unconfirmed recovery blocked before serving")
        for fault in ("operator_exit", "timer_loss"):
            guard = Guard()
            async with await start(guard) as live:
                port = live.sockets[0].getsockname()[1]
                timer, start_ns = arm_timer(guard.path)
                actor = CTX.Process(target=cutoff, args=(guard.path, start_ns))
                actor.start()
                finish(actor)
                await request(replay.TOKENIZE, 503)
                if fault == "timer_loss":
                    # Stop only this disposable test child.
                    timer.terminate()
                    timer.join(2)
                    assert timer.exitcode is not None and timer.exitcode != 0
                    timer.close()
                    await asyncio.sleep(max(0, (start_ns + 630_000_000 - now()) / 1e9))
                    assert (guard.path / "closed").is_file()
                else:
                    # Deliberately stall this fixture's event loop until independent release.
                    finish(timer)
                    assert (guard.path / "spent").is_file() and not (
                        guard.path / "closed"
                    ).exists()
                await request(replay.TOKENIZE, 200)
                assert guard.uncertain == (fault == "timer_loss")
                print(fault, "503 -> 200, uncertainty", guard.uncertain)
        async with await start(Guard()) as live:
            port = live.sockets[0].getsockname()[1]
            await request(replay.TOKENIZE, 200)
            print("fresh generation open despite stale previous marker")
        path = Guard().path
        timer, _ = arm_timer(path)
        finish(timer)
        assert (path / "spent").exists()
        try:
            (path / "ready").rename(path / "closed")
        except FileNotFoundError:
            print("late activation denied")
        else:
            raise AssertionError("stale activation")


if __name__ == "__main__":
    if not (
        __debug__
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
    ):
        raise SystemExit("use python3 -IBS tools/owner43_start.py <source directory>")
    os.umask(0o077)
    r = load_replay()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        r.load(Path(sys.argv[1]), base)
        gateway, digest = r.candidate(base)
        assert digest == BOUNDARY
        file_check = Path.is_file

        def synthetic_marker(path):
            return path.name == "srbmod-gpu.active" or file_check(path)

        with patch.object(Path, "is_file", synthetic_marker):
            state = coordinator(Path(sys.argv[1]), base)
            asyncio.run(asyncio.wait_for(run(r, gateway, base, state), 12))
