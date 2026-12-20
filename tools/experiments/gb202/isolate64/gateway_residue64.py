"""Offline AF_UNIX gateway fixture. Invoke as a standalone process.

Usage: python -IBS gateway_residue64.py --fixtures DIR
DIR contains original.py, responder52.py and work/server_control/*.py.
No operator module, customer data, runtime files, DNS or IP traffic.
"""

import argparse
import asyncio
import hashlib
import importlib.util
import json
import socket
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

DIGEST = {
    "original.py": "4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d",
    "responder52.py": "ee18200737cae625288ec6fc837cce989b91febc8331d8dc0e71e5c5e29ff2eb",
    "work/server_control/inference_proxy.py": "a2167a605c86568715b0647790b7a90b0f4c865885cc4d898d8d222c80b883c0",
    "work/server_control/inference_profiles.py": "6be2a29263bfac08aeb7d459225574326939511cfcbee510ff2c17c6d0e94fe2",
    "work/server_control/__init__.py": "778d8d5eb60d8609f198c20a7fe8db3bf586dcd41c6d16ebcd3d0b064cb1b443",
    "work/server_control/cli.py": "e81ddc7cfa30bfd10f619831f72a58f671552ed9cbd816eb129b532bbf150737",
}
NS = 1_000_000_000
TIME = 123 * NS
LEASE = (TIME - NS, TIME + 7 * NS)
BODY = b'{"messages":[{"role":"user","content":"synthetic"}],"stream":true}'
DATA = (
    b'data: {"choices":[{"delta":{"content":"sample"}}]}\n\n' * 4096
    + b"data: [DONE]\n\n"
)
SSE_HEADER = (
    b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
)
# Keep the stream lengths equal. A different request must produce different bytes
# even when the same three handler stages overlap.
PROMPTS = {"synthetic": 9, "slow": 10, "queued": 11, "upload": 12}
STREAMS = {
    9: DATA,
    10: DATA.replace(b"sample", b"slow01"),
    11: DATA.replace(b"sample", b"wait02"),
    12: DATA.replace(b"sample", b"body03"),
}
NOTICE = "Scheduled maintenance. Please try again later."
INTERIM = b"HTTP/1.1 100 Continue\r\n\r\n"
CHAT = "/v1/chat/completions"
SHORT = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
COUNTS = Counter()


def guard(event, args):
    if (
        event == "socket.sendmsg"
        and args[0].family == socket.AF_UNIX
        and args[1] is None
    ):
        return
    if event == "socket.__new__" and args[1] == socket.AF_UNIX:
        COUNTS["unix"] += 1
        return
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system")):
        COUNTS["blocked"] += 1
        raise AssertionError("only socketpair allowed")
    if (
        event == "open"
        and isinstance(args[0], str)
        and args[0].startswith(
            (
                "/proc/",
                "/sys/",
                "/etc/server-control/",
                "/opt/server-control/",
                "/run/",
                "/var/lib/",
            )
        )
    ):
        COUNTS["blocked"] += 1
        raise AssertionError("no runtime input")


def fixtures(root):
    for name, digest in DIGEST.items():
        p = root / name
        assert p.resolve() == p and hashlib.sha256(p.read_bytes()).hexdigest() == digest
    sys.path.insert(0, str(root / "work"))
    from server_control import inference_proxy as new

    sys.path.pop(0)
    assert (
        Path(new.__file__).resolve() == root / "work/server_control/inference_proxy.py"
    )

    def load(name):
        spec = importlib.util.spec_from_file_location(name[:-3], root / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    old, side = load("original.py"), load("responder52.py")
    side.api = old
    return old, new, side


def request(path=CHAT, expect=False, auth=True, prompt="synthetic"):
    is_get = path == "/health"
    body = b"" if is_get else BODY.replace(b"synthetic", prompt.encode("ascii"))
    method = b"GET" if is_get else b"POST"
    head = (
        method
        + b" "
        + path.encode()
        + b" HTTP/1.1\r\nHost: test.invalid\r\n"
        + (b"Authorization: Bearer synthetic\r\n" if auth else b"")
        + b"Content-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
        + (b"Expect: 100-continue\r\n" if expect else b"")
        + b"\r\n"
    )
    return head, body


def delivered(data, stream=9):
    h, body = data.split(b"\r\n\r\n", 1)
    assert h.startswith(b"HTTP/1.1 200 ") and b"Content-Type: text/event-stream" in h
    assert body == STREAMS[stream], (stream, len(body), body[-50:])


def maintenance(data, message=NOTICE):
    h, body = data.split(b"\r\n\r\n", 1)
    assert h.startswith(b"HTTP/1.1 503 ") and INTERIM not in data
    assert b"Retry-After: 7" in h.split(b"\r\n") and b"Connection: close" in h.split(
        b"\r\n"
    )
    assert b"Content-Length: %d" % len(body) in h.split(b"\r\n")
    assert b"Cache-Control: no-store" in h.split(b"\r\n")
    assert b"Content-Type: application/json" in h.split(b"\r\n")
    assert json.loads(body) == {
        "error": {"message": message, "code": "scheduled_maintenance"}
    }


class Upstream:
    def __init__(self, lab):
        self.lab = lab
        self.reader = asyncio.StreamReader()

    def write(self, data):
        head, body = data.split(b"\r\n\r\n", 1)
        path = head.split()[1].decode()
        response = SHORT
        if path == CHAT:
            prefix, stream = json.loads(body)["kv_transfer_params"]["prompt_token_ids"]
            assert prefix == 7 and stream in STREAMS
            response = SSE_HEADER + STREAMS[stream]
        self.lab.events.append("dispatch:" + path)
        self.reader.feed_data(response)
        self.reader.feed_eof()

    async def drain(self):
        pass

    def close(self):
        pass

    async def wait_closed(self):
        pass


class Connection:
    """A real pair with a deliberately small server send buffer."""

    async def setup(self, lab):
        self.lab = lab
        self.client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.client.setblocking(False)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        self.reader, self.writer = await asyncio.open_connection(sock=server)
        self.writer.transport.set_write_buffer_limits(high=1024, low=512)
        self.read_once = asyncio.Event()
        self.pressure = asyncio.Event()
        real_read, real_drain = self.reader.read, self.writer.drain

        async def read(n):
            data = await real_read(n)
            self.read_once.set()
            return data

        async def drain():
            if self.writer.transport.get_write_buffer_size() > 1024:
                self.pressure.set()
            await real_drain()

        self.reader.read = read
        self.writer.drain = drain
        self.task = asyncio.create_task(lab.gateway.handle(self.reader, self.writer))
        lab.connections.append(self)
        return self

    async def send(self, data):
        await asyncio.get_running_loop().sock_sendall(self.client, data)

    async def recv(self, prefix=False):
        data = bytearray()
        while True:
            chunk = await asyncio.get_running_loop().sock_recv(self.client, 16384)
            if not chunk:
                assert not prefix
                self.lab.read_to_eof.add(self)
                await self.task
                self.client.close()
                return bytes(data)
            data.extend(chunk)
            if prefix:
                assert bytes(data) == INTERIM[: len(data)]
                if len(data) == len(INTERIM):
                    return bytes(data)


class Lab:
    def __init__(self, api):
        self.api = api
        self.events = []
        self.connections = []
        self.read_to_eof = set()
        self.closed = False
        self.profile = api.InferenceProfile("test", "synthetic", 4096, 1, 4, 0)
        self.gateway = api.InferenceGateway(self, b"x" * 32)

    def resolve(self, token, _source):
        return self.profile if token == b"synthetic" else None

    def snapshot(self):
        return SimpleNamespace(engine_context=4096)

    async def engine(self, *args):
        engine = Upstream(self)
        return engine.reader, engine

    async def control(self, _control, action, *_a, **_kw):
        self.events.append(action)
        return {"ok": True, "forward": True}

    async def render(self, _engine, _path, body, _priority):
        self.events.append("render")
        prompt = json.loads(body)["messages"][0]["content"]
        return 200, json.dumps({"token_ids": [7, PROMPTS[prompt]]}).encode()

    async def begin(self, data=b""):
        c = await Connection().setup(self)
        if data:
            await c.send(data)
        return c

    def drained(self):
        return (
            self.read_to_eof == set(self.connections)
            and all(c.task.done() for c in self.connections)
            and not self.gateway.pending_completions
            and all(
                not x.waiting and not x.active
                for x in self.gateway.limiter.gates.values()
            )
            and self.events.count("release") == self.events.count("admit")
            and "disconnect" not in self.events
        )

    async def exercise(self, scenario):
        api = self.api
        aio = SimpleNamespace(**vars(asyncio))
        aio.open_connection = self.engine
        try:
            with (
                patch.object(api, "asyncio", aio),
                patch.object(api, "upstream_json", self.render),
                patch.object(api, "control_request", self.control),
                patch.object(
                    api,
                    "_maintenance_interval",
                    lambda: LEASE if self.closed else None,
                    create=True,
                ),
                patch.object(
                    api, "_notice_text", lambda *_: api.DEFAULT_NOTICE, create=True
                ),
                patch.object(
                    api,
                    "time",
                    SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda _: TIME),
                    create=True,
                ),
            ):
                return await asyncio.wait_for(scenario(self), timeout=5)
        finally:
            for c in self.connections:
                if not c.task.done():
                    c.task.cancel()
                c.writer.close()
                c.client.close()
            await asyncio.gather(
                *(c.task for c in self.connections), return_exceptions=True
            )


async def active_set(lab):
    # A slow client blocks actual kernel writes. A second generation is in
    # the gateway queue and a third upload received its 100 before closure.
    first = await lab.begin(b"".join(request(prompt="slow")))
    await first.pressure.wait()
    assert first.writer.transport.get_write_buffer_size() > 1024
    second = await lab.begin(b"".join(request(prompt="queued")))
    gate = lab.gateway.limiter.gates["test"]
    while gate.waiting != 1:
        await asyncio.sleep(0)
    cont, body = request(expect=True, prompt="upload")
    third = await lab.begin(cont)
    assert await third.recv(prefix=True) == INTERIM
    await third.send(body[:5])
    assert not lab.drained()
    return first, second, third, body[5:]


async def accepted(lab):
    first, second, third, tail = await active_set(lab)
    h, body = request("/tokenize")
    partial = await lab.begin(h[:-2])
    await partial.read_once.wait()
    idle = await lab.begin()
    lab.closed = True
    baseline = lab.events.copy()
    await partial.send(h[-2:] + body)
    await idle.send(h + body)
    third_new = await lab.begin(b"".join(request()))
    unauthorized = await lab.begin(b"".join(request(auth=False)))
    for c in (partial, idle, third_new):
        maintenance(await c.recv())
    assert (await unauthorized.recv()).startswith(b"HTTP/1.1 401 ")
    assert lab.events == baseline and not lab.drained()
    await third.send(tail)
    for c, stream in ((first, 10), (second, 11), (third, 12)):
        assert not lab.drained()
        delivered(await c.recv(), stream)
    assert lab.drained()
    assert Counter(lab.events) == Counter(
        {"reserve": 3, "render": 3, "admit": 3, "release": 3, "dispatch:" + CHAT: 3}
    )
    lab.closed = False
    reopened = await lab.begin(b"".join(request()))
    delivered(await reopened.recv())
    assert lab.drained()
    assert lab.events.count("dispatch:" + CHAT) == 4


async def late_old(lab):
    head, body = request("/tokenize")
    partial = await lab.begin(head[:-2])
    await partial.read_once.wait()
    idle = await lab.begin()
    lab.closed = True
    await partial.send(head[-2:] + body)
    await idle.send(head + body)
    assert await partial.recv() == SHORT
    assert await idle.recv() == SHORT
    assert lab.events == ["dispatch:/tokenize"] * 2 and lab.drained()


async def reopen_while_busy(lab):
    held = await lab.begin(b"".join(request()))
    await held.pressure.wait()
    lab.closed = True
    assert not lab.drained()
    # Abort maintenance instead of evicting an unfinished delivery.
    lab.closed = False
    assert not lab.drained()
    delivered(await held.recv())
    assert lab.drained()


async def partial_upload(lab):
    head, body = request(expect=True)
    accepted = await lab.begin(head)
    assert await accepted.recv(prefix=True) == INTERIM
    lab.closed = True
    assert not lab.drained()
    await accepted.send(body)
    delivered(await accepted.recv())
    assert lab.drained() and lab.events.count("dispatch:" + CHAT) == 1


async def release_before_read(lab):
    # A small upstream response fits in the local socket. The handler exits
    # before the client consumes any response bytes.
    c = await lab.begin(b"".join(request("/tokenize")))
    await c.task
    assert not lab.drained()
    assert await c.recv() == SHORT and lab.drained()


async def refused_upload(lab):
    h, _body = request(expect=True)
    c = await lab.begin(h[:-1])
    await c.read_once.wait()
    lab.closed = True
    await c.send(h[-1:])
    maintenance(await c.recv())
    assert not lab.events and lab.drained()


class BridgeSocket:
    """Only address metadata is synthetic, send/recv/shutdown are real."""

    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.raw.close()

    def getpeername(self):
        return ("192.0.2.7", 12345)

    def __getattr__(self, name):
        return getattr(self.raw, name)


def diverted(lab, responder, auth=True, message=None):
    front = ("192.0.2.8", 8080)
    client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(1)
    with (
        client,
        server,
        patch.object(responder, "original", lambda _: front),
        patch.object(
            responder, "_notice_text", lambda *_: message or responder.DEFAULT_NOTICE
        ),
        patch.object(responder, "now", lambda: TIME),
    ):
        client.sendall(b"".join(request(auth=auth)))
        client.shutdown(socket.SHUT_WR)
        responder.answer(BridgeSocket(server), front, lab, lambda: (1, 2, *LEASE))
        chunks = bytearray()
        while data := client.recv(4096):
            chunks.extend(data)
        return bytes(chunks)


async def original_proven(lab):
    # Positive proof at the synthetic client. This is intentionally stronger
    # than merely seeing an established socket or a coordinator completion.
    good = await lab.begin(b"".join(request()))
    await good.pressure.wait()
    head = await asyncio.get_running_loop().sock_recv(good.client, 512)
    assert head.startswith(b"HTTP/1.1 200 ") and b"data:" in head
    assert not lab.drained()
    lab.closed = True
    existing = lab.events.copy()
    maintenance(diverted(lab, lab.side))
    assert diverted(lab, lab.side, auth=False).startswith(b"HTTP/1.1 401 ")
    assert lab.events == existing and not lab.drained()
    delivered(head + await good.recv())
    assert lab.drained() and lab.events.count("dispatch:" + CHAT) == 1
    lab.closed = False
    fresh = await lab.begin(b"".join(request()))
    delivered(await fresh.recv())
    assert lab.drained() and lab.events.count("dispatch:" + CHAT) == 2


async def old_mixed(lab):
    # The fixture knows each accepted handler. No production observation
    # of this membership, packet filtering, or separate route is assumed.
    first, second, third, tail = await active_set(lab)
    lab.closed = True
    existing = lab.events.copy()
    maintenance(diverted(lab, lab.side))
    assert lab.events == existing and not lab.drained()
    await third.send(tail)
    for c, stream in ((first, 10), (second, 11), (third, 12)):
        assert not lab.drained()
        delivered(await c.recv(), stream)
    assert lab.drained()
    assert Counter(lab.events) == Counter(
        {"reserve": 3, "render": 3, "admit": 3, "release": 3, "dispatch:" + CHAT: 3}
    )


async def incomplete_delivery(lab):
    c = await lab.begin(b"".join(request()))
    await c.pressure.wait()
    lab.closed = True
    assert not lab.drained()
    # Peer disappeared instead of acknowledging the response. A zero count
    # of active handlers must not convert this outcome into delivery.
    c.client.close()
    await c.task
    assert "disconnect" in lab.events and not lab.drained()
    lab.closed = False


async def custom_notice(lab):
    # Exercise formatting and transport only. Operator file selection is external.
    lab.closed = True
    message = "Maintenance in progress. Please retry shortly."
    assert message != lab.api.DEFAULT_NOTICE and message != lab.side.DEFAULT_NOTICE
    with patch.object(lab.api, "_notice_text", lambda *_: message):
        c = await lab.begin(b"".join(request()))
        maintenance(await c.recv(), message)
    maintenance(diverted(lab, lab.side, message=message), message)
    assert not lab.events and lab.drained()
    lab.closed = False
    fresh = await lab.begin(b"".join(request()))
    delivered(await fresh.recv())
    assert lab.events.count("dispatch:" + CHAT) == 1 and lab.drained()


async def run(old, new, side):
    assert len(set(STREAMS.values())) == 4 and all(
        len(s) == len(DATA) for s in STREAMS.values()
    )
    cases = [
        ("late-old", old, late_old),
        ("old-delivering", old, original_proven),
        ("old-accepted-set", old, old_mixed),
        ("accepted-set", new, accepted),
        ("late-expect", new, refused_upload),
        ("custom-notice", new, custom_notice),
    ]
    for name, module in (("current", old), ("candidate", new)):
        cases.extend(
            [
                (name + "-abort", module, reopen_while_busy),
                (name + "-loss", module, incomplete_delivery),
                (name + "-accepted-upload", module, partial_upload),
                (name + "-handler-before-read", module, release_before_read),
            ]
        )
    for name, module, case in cases:
        lab = Lab(module)
        lab.side = side
        await lab.exercise(case)
        print(name, "PASS")
    print("cases", len(cases), "SSE bytes", len(DATA))
    for k, body in STREAMS.items():
        print("stream", k, "sha256", hashlib.sha256(body).hexdigest())


if __name__ == "__main__":
    if (
        not __debug__
        or not sys.flags.isolated
        or not sys.dont_write_bytecode
        or not sys.flags.no_site
    ):
        raise RuntimeError("run in isolated mode with -IBS")
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path, required=True)
    args = parser.parse_args()
    sys.addaudithook(guard)
    old, new, side = fixtures(args.fixtures.resolve())
    asyncio.run(run(old, new, side))
    assert COUNTS["blocked"] == 0 and COUNTS["unix"] > 0
    print("AF_UNIX sockets", COUNTS["unix"], "unexpected operations", COUNTS["blocked"])
