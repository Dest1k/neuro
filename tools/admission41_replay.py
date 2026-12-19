"""Loopback HTTP replay against pinned source. No deployment or real inference."""

import asyncio
import hashlib
import json
import secrets
import sys
import tempfile
import time
from pathlib import Path

PINS = {
    "__init__": "778d8d5eb60d8609f198c20a7fe8db3bf586dcd41c6d16ebcd3d0b064cb1b443",
    "cli": "e81ddc7cfa30bfd10f619831f72a58f671552ed9cbd816eb129b532bbf150737",
    "inference_profiles": "6be2a29263bfac08aeb7d459225574326939511cfcbee510ff2c17c6d0e94fe2",
    "inference_proxy": "4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d",
}
LOOP = "127.0.0.1"
CHAT = "/v1/chat/completions"
TOKENIZE = "/tokenize"
CHECKS = ("/health", "/v1/models")
PROOF = b"X-Test-Probe"


def load(root, directory):
    # Import only the four verified copies. Ignore bytecode and local settings.
    from importlib import import_module

    package = directory / "server_control"
    package.mkdir()
    for name, digest in PINS.items():
        data = (root / (name + ".py")).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"unverified source: {name}")
        (package / (name + ".py")).write_bytes(data)
    sys.path.insert(0, str(directory))
    try:
        return import_module("server_control.inference_proxy")
    finally:
        sys.path.pop(0)


def candidate(directory):
    """Try a two-point edit on the private temporary copy and reverse it byte for byte."""
    from importlib.util import module_from_spec, spec_from_file_location

    source = (directory / "server_control" / "inference_proxy.py").read_bytes()
    if hashlib.sha256(source).hexdigest() != PINS["inference_proxy"]:
        raise ValueError("unexpected handler")
    signature = b"    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:"
    boundary = b'            generation = method == "POST" and path == CHAT_PATH'
    edits = [
        (
            signature,
            b"""    async def handle(self, reader, writer):
        guard = self.maintenance
        task = asyncio.current_task()
        try:
            return await self._transaction(reader, writer, guard)
        except BaseException:
            guard.uncertain = True
            raise
        finally:
            guard.users.discard(task)
            guard.probes.discard(task)

    async def _transaction(self, reader, writer, guard):""",
        ),
        (
            boundary,
            b"""            guard.admit(profile, method, path, head)
"""
            + boundary,
        ),
    ]
    text = source
    for old, new in edits:
        assert text.count(old) == 1
        text = text.replace(old, new)
    with tempfile.TemporaryDirectory() as isolated:
        path = Path(isolated) / "inference_proxy.py"
        path.write_bytes(source)
        try:
            path.write_bytes(text)
            spec = spec_from_file_location("admission_candidate", path)
            mod = module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            reverse = path.read_bytes()
            for old, new in reversed(edits):
                assert reverse.count(new) == 1
                reverse = reverse.replace(new, old)
            path.write_bytes(reverse)
            assert path.read_bytes() == source
    return mod, hashlib.sha256(text).hexdigest()


class Trial:
    """One attempt. Use the boot clock, with a shorter scale only for timeout tests."""

    def __init__(self, proxy, scale=1):
        self.proxy = proxy
        self.users = set()
        self.probes = set()
        self.proof = None
        self.scale = scale
        self.end = None
        self.spent = self.uncertain = False

    def close(self, prepared, armed):
        if self.spent or self.uncertain or not (prepared and armed):
            return False
        self.spent = True
        self.end = time.clock_gettime(time.CLOCK_BOOTTIME) + 125 * self.scale
        return True

    def reopen(self):
        self.end = None
        self.proof = None

    def closed(self):
        if self.end is not None and time.clock_gettime(time.CLOCK_BOOTTIME) >= self.end:
            self.reopen()
        return self.end is not None

    def issue(self, profile, path):
        assert self.closed() and path in CHECKS and self.proof is None
        value = secrets.token_hex(32).encode()
        self.proof = profile.key_id, path, value
        return value

    def admit(self, profile, method, path, head):
        task = asyncio.current_task()
        if self.closed():
            values = self.proxy.header_values(head, PROOF.lower())
            if (
                method == "GET"
                and path in CHECKS
                and self.proxy.request_length(head) == 0
                and len(values) == 1
                and self.proof is not None
                and self.proof[:2] == (profile.key_id, path)
                and secrets.compare_digest(values[0], self.proof[2])
            ):
                self.proof = None
                self.probes.add(task)
                return
            raise self.proxy.BadRequest("maintenance", 503)
        self.users.add(task)


def request(key, path, proof=None, expect=False):
    data = {
        CHAT: b'{"messages":[{"role":"user","content":"fixture"}],"max_tokens":1}',
        TOKENIZE: b'{"prompt":"fixture"}',
    }.get(path, b"")
    method = "POST" if data else "GET"
    lines = [
        f"{method} {path} HTTP/1.1".encode(),
        b"Host: test",
        b"Connection: close",
        f"Content-Length: {len(data)}".encode(),
    ]
    if key:
        lines.append(b"Authorization: Bearer " + key)
    if proof:
        lines.append(PROOF + b": " + proof)
    if expect:
        lines.append(b"Expect: 100-continue")
    return b"\r\n".join(lines) + b"\r\n\r\n", data


async def replay(g, directory):
    # No settings or credentials are read from the machine.
    key, denied, other = (secrets.token_hex(32).encode() for _ in range(3))
    cfg = directory / "synthetic.json"
    cfg.write_text(
        json.dumps(
            {
                "version": 1,
                "keys": [
                    {
                        "key_id": hashlib.sha256(k).hexdigest(),
                        "concurrency": 1,
                        "queue": 2,
                        "allow": ["192.0.2.1/32"] if k == denied else [],
                    }
                    for k in (key, denied, other)
                ],
            }
        )
    )
    store = g.ProfileStore(config_path=cfg)
    profile = store.resolve(key, LOOP)
    routed, actions, failures = [], [], []
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = {}
    tasks = set()

    def control(method, path, body, timeout):
        actions.append(path)
        return {"ok": True, "forward": True}

    async def engine(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            assert (
                PROOF.lower() not in head.lower()
                and b"authorization:" not in head.lower()
            )
            await reader.readexactly(g.request_length(head))
            path = g.request_route(head)[1]
            routed.append(path)
            if path == CHAT:
                entered.set()
                await finish.wait()
            body = {
                g.RENDER_PATH: {"token_ids": [1]},
                "/v1/models": {"data": [{"id": "test"}]},
            }.get(path, {"ok": True})
            writer.write(g.http_response(200, body))
            await writer.drain()
        except (
            AssertionError,
            OSError,
            asyncio.IncompleteReadError,
            g.BadRequest,
        ) as exc:
            failures.append(type(exc).__name__)
        finally:
            await g.close_writer(writer)

    async def handle(reader, writer):
        task = asyncio.current_task()
        tasks.add(task)
        port = writer.get_extra_info("peername")[1]
        consumed = asyncio.Event()
        calls[port] = task, consumed
        read = reader.read

        async def observed(n):
            data = await read(n)
            consumed.set()
            return data

        reader.read = observed
        try:
            await gateway.handle(reader, writer)
        finally:
            tasks.discard(task)

    async def connect():
        reader, writer = await asyncio.open_connection(LOOP, port)
        client = writer.get_extra_info("sockname")[1]
        while client not in calls:
            await asyncio.sleep(0)
        task, consumed = calls.pop(client)
        return reader, writer, task, consumed

    async def answer(conn, data, status):
        reader, writer, task, _ = conn
        if data:
            writer.write(data)
            await writer.drain()
        reply = await reader.read()
        await task
        await g.close_writer(writer)
        assert reply.startswith(f"HTTP/1.1 {status} ".encode()), (status, reply[:12])
        assert reply.count(b"HTTP/1.1 ") == 1
        return json.loads(reply.split(b"\r\n\r\n", 1)[1])

    async def single(path, status, token=key, proof=None):
        return await answer(
            await connect(), b"".join(request(token, path, proof)), status
        )

    async def fragment():
        conn = await connect()
        head, data = request(key, TOKENIZE)
        conn[1].write(head[:-2])
        await conn[3].wait()
        assert not conn[2].done()
        return conn, head[-2:] + data

    backend = await asyncio.start_server(engine, LOOP, 0)
    async with backend:
        gateway = g.InferenceGateway(
            store,
            secrets.token_bytes(32),
            control,
            (LOOP, backend.sockets[0].getsockname()[1]),
        )
        frontend = await asyncio.start_server(handle, LOOP, 0)
        async with frontend:
            port = frontend.sockets[0].getsockname()[1]
            # Control: finish a header on a connection accepted after an empty snapshot.
            assert not tasks
            old, suffix = await fragment()
            assert not actions and not routed
            await answer(old, suffix, 200)
            await single(TOKENIZE, 200)
            assert routed == [TOKENIZE, TOKENIZE] and not actions

            # Model the other choice: disrupt a connection after explicit acceptance.
            interrupted = await connect()
            header, _ = request(key, TOKENIZE, expect=True)
            interrupted[1].write(header)
            assert (
                await interrupted[0].readuntil(b"\r\n\r\n")
                == b"HTTP/1.1 100 Continue\r\n\r\n"
            )
            interrupted[1].transport.abort()
            await interrupted[2]
            assert routed == [TOKENIZE, TOKENIZE] and not gateway.buffer_budget.used

            # Check one transaction per connection even on a keep-alive request.
            keep, _ = request(key, "/health")
            await answer(
                await connect(),
                keep.replace(b"Connection: close", b"Connection: keep-alive"),
                200,
            )
            assert routed == [TOKENIZE, TOKENIZE, "/health"]
            # The same immutable gateway rejects a pipelined pair in one read.
            await answer(await connect(), keep + keep, 400)
            assert routed == [TOKENIZE, TOKENIZE, "/health"]
            original = g
            g, candidate_sha = candidate(directory)
            gateway = g.InferenceGateway(
                store,
                secrets.token_bytes(32),
                control,
                (LOOP, backend.sockets[0].getsockname()[1]),
            )
            trial = gateway.maintenance = Trial(g)
            assert not trial.close(False, True) and not trial.close(True, False)
            assert not trial.closed()
            old, suffix = await fragment()
            blank = await connect()
            first = asyncio.create_task(single(CHAT, 200))
            await entered.wait()
            second = asyncio.create_task(single(CHAT, 200))
            gate = gateway.limiter.gate(profile)
            while gate.waiting != 1:
                await asyncio.sleep(0)
            upload = await connect()
            head, body = request(key, TOKENIZE, expect=True)
            upload[1].write(head)
            assert (
                await upload[0].readuntil(b"\r\n\r\n")
                == b"HTTP/1.1 100 Continue\r\n\r\n"
            )
            assert gate.active == gate.waiting == 1 and len(trial.users) == 3
            assert trial.close(True, True)
            assert not trial.close(True, True)
            before = routed.copy(), sorted(actions)
            await answer(old, suffix, 503)
            await answer(blank, b"".join(request(key, CHAT)), 503)
            # A new Expect request must receive no preliminary 100.
            await answer(await connect(), request(key, CHAT, expect=True)[0], 503)
            for path in (*CHECKS, CHAT, TOKENIZE):
                await single(path, 503)
            await single(CHAT, 401, token=None)
            await single(CHAT, 403, token=denied)
            for path in CHECKS:
                proof = trial.issue(profile, path)
                await single(path, 401, token=None, proof=proof)
                await single(path, 503, token=other, proof=proof)
                await single(path, 503, proof=b"invalid")
                await single(CHAT, 503, proof=proof)
                await single(CHECKS[1 - CHECKS.index(path)], 503, proof=proof)
                result = await single(path, 200, proof=proof)
                if path == "/v1/models":
                    assert result["data"] == [{"id": "test"}]
                await single(path, 503, proof=proof)
            assert routed == before[0] + list(CHECKS) and sorted(actions) == before[1]
            assert len(trial.users) == 3 and not trial.probes
            assert gate.active == gate.waiting == 1
            await answer(upload, body, 200)
            assert len(trial.users) == 2
            finish.set()
            results = await asyncio.gather(first, second)
            assert results == [{"ok": True}] * 2
            assert routed.count(CHAT) == routed.count(g.RENDER_PATH) == 2
            assert sorted(actions) == sorted(["/reserve", "/admit", "/release"] * 2)
            assert not (
                trial.users or trial.probes or tasks or gateway.pending_completions
            )
            assert gate.active == gate.waiting == gateway.buffer_budget.used == 0
            assert trial.closed() and not trial.uncertain
            trial.reopen()
            trial.reopen()
            assert not trial.close(True, True)
            await single(TOKENIZE, 200)
            for path in CHECKS:
                await single(path, 401, token=None)
                await single(path, 200)
            # Cancel an accepted upload. No false clear on incomplete cleanup.
            lost = await connect()
            lost[1].write(head)
            assert (
                await lost[0].readuntil(b"\r\n\r\n") == b"HTTP/1.1 100 Continue\r\n\r\n"
            )
            assert len(trial.users) == 1
            lost[2].cancel()
            await asyncio.gather(lost[2], return_exceptions=True)
            await g.close_writer(lost[1])
            assert lost[2].cancelled() and trial.uncertain and not trial.users
            assert not gateway.buffer_budget.used
            # Separate fixtures. A short-lived child requests closure then exits.
            # Timer ownership stays with the fixture, independent of the requester.
            for timed in (True, False):
                assert not tasks
                gateway = g.InferenceGateway(
                    store,
                    secrets.token_bytes(32),
                    control,
                    (LOOP, backend.sockets[0].getsockname()[1]),
                )
                trial = gateway.maintenance = Trial(g, scale=0.001)
                loop = asyncio.get_running_loop()
                returned = asyncio.Event()

                def expire(current=trial, done=returned):
                    assert current.end is not None
                    current.reopen()
                    done.set()

                requester = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-IBS",
                    "-c",
                    "print('request', flush=True)",
                    stdout=asyncio.subprocess.PIPE,
                )
                assert await requester.stdout.readline() == b"request\n"
                timer = loop.call_later(0.105, expire)
                assert trial.close(True, not timer.cancelled())
                if not timed:
                    timer.cancel()  # fault injection for the hard lease
                assert await requester.wait() == 0
                await single(TOKENIZE, 503)
                if timed:
                    await returned.wait()
                    assert trial.end is None
                else:
                    await asyncio.sleep(0.130)
                    assert not returned.is_set() and trial.end is not None
                await single(TOKENIZE, 200)
                assert (
                    not trial.uncertain
                    and not trial.closed()
                    and not trial.close(True, True)
                )
            assert not (failures or tasks or trial.probes or trial.users)
            assert not trial.uncertain
            gateway = original.InferenceGateway(
                store,
                secrets.token_bytes(32),
                control,
                (LOOP, backend.sockets[0].getsockname()[1]),
            )
            await single(TOKENIZE, 200)
    print("keep_alive=200_eof pipelined_pair=400 original_recheck=200")
    print("candidate_sha256=" + candidate_sha + " reverse=exact")
    print("control old_fragment=200 local=200 coordinator=0 cut_after_100=no_forward")
    print("trial old_fragment=503 old_blank=503 expect=503 local_routes=4x503")
    print(
        "probes health=401/200 models=401/200 wrong_profile/route/value/post/replay=503 auth=401/403"
    )
    print(
        "drain active=200 queued=200 continued_upload=200 releases=2 pending=0 cancelled=uncertain"
    )
    print(
        "return explicit=200 checks=401/200 fixture_timer_105ms=200 expiry_125ms=200 rearm=denied"
    )


if __name__ == "__main__":
    if not (
        __debug__
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
    ):
        raise SystemExit(
            "use python3 -IBS tools/admission41_replay.py <pinned module directory>"
        )
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(
            asyncio.wait_for(replay(load(Path(sys.argv[1]), Path(tmp)), Path(tmp)), 10)
        )
