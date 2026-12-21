"""Exercise the admission boundary in pinned gateway copies, using only socketpair.

python3 -IBS gateway_boundary2.py --fixtures DIR
The adjacent gateway_residue64.py specifies the six private fixture inputs.
"""

import argparse
import asyncio
import hashlib
import importlib.util
import os
import socket
import stat
import sys
from contextlib import contextmanager
from functools import partial as bind
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def fixture_module():
    path = Path(__file__).with_name("gateway_residue64.py")
    digest = "e1ce6984acd427b040942ba9390b01397ef0dec839445041bd3689a7de862db8"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    spec = importlib.util.spec_from_file_location("residue", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


f = fixture_module()
ROUTES = ("/health", "/v1/models", "/tokenize", f.CHAT)


def request(route):
    if route == "/v1/models":
        head, body = f.request("/health")
        return head.replace(b"/health", b"/v1/models"), body
    return f.request(route)


def padded(header, extra):
    assert header.endswith(b"\r\n\r\n")
    return header[:-2] + b"X-Test: z" + b"x" * extra + b"\r\n\r\n"


def silent(connection):
    assert not connection.task.done()
    try:
        connection.client.recv(1, socket.MSG_PEEK)
    except BlockingIOError:
        return
    raise AssertionError("unexpected data or EOF")


async def observed_request(lab, wire):
    """Wait for consumption of this exact prefix in the handler, not just send()."""
    c = await lab.begin()
    consumed = bytearray()
    seen = asyncio.Event()
    real = c.reader.read

    async def read(n):
        data = await real(n)
        if not seen.is_set():
            consumed.extend(data)
            if len(consumed) >= len(wire):
                seen.set()
        return data

    c.reader.read = read
    await c.send(wire)
    await seen.wait()
    assert consumed == wire
    return c


def delivered(route, data):
    if route == f.CHAT:
        f.delivered(data)
    else:
        assert data == f.SHORT


class Lease:
    """Synthetic read-only inputs to the candidate's actual decision function."""

    boot = b"00000000-0000-0000-0000-000000000001"
    record = b"scheduled_maintenance %s %d %d\n" % (boot, *f.LEASE)

    def __init__(self, api):
        self.api = api
        self.now = f.TIME
        self.published = False
        self.reads = 0
        self.publish_at = None

    def open(self, path, flags):
        assert path == self.api.MAINTENANCE_FILE
        assert flags == os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        # Force the two possible orders of the initial lookup and publication.
        if self.publish_at == "before":
            self.published = True
        found = self.published
        if self.publish_at == "after":
            self.published = True
        self.publish_at = None
        if not found:
            raise FileNotFoundError
        self.reads += 1
        return 42

    def clock(self, clock_id):
        assert clock_id == 7
        return self.now

    @contextmanager
    def inputs(self, interval):
        if interval is None:  # no admission hook in the deployed source
            yield
            return
        meta = SimpleNamespace(
            st_mode=stat.S_IFREG | 0o600,
            st_uid=0,
            st_gid=0,
            st_nlink=1,
            st_size=len(self.record),
        )
        fs = SimpleNamespace(
            O_RDONLY=os.O_RDONLY,
            O_NONBLOCK=os.O_NONBLOCK,
            O_NOFOLLOW=os.O_NOFOLLOW,
            open=self.open,
            read=lambda fd, n: self.record[:n],
            fstat=lambda fd: meta,
            close=lambda fd: None,
        )
        with (
            patch.object(self.api, "_maintenance_interval", interval),
            patch.object(self.api, "os", fs),
            patch.object(
                self.api, "BOOT_ID_FILE", SimpleNamespace(read_bytes=lambda: self.boot)
            ),
            patch.object(self.api.time, "clock_gettime_ns", self.clock),
        ):
            yield

    async def lose_controller(self):
        armed = asyncio.Event()

        async def controller():
            self.published = True
            armed.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(controller())
        await armed.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and self.published


class Delayed(f.Lab):
    """First upstream sees the request, but cannot supply a byte until released."""

    def __init__(self, api):
        super().__init__(api)
        self.arrived = asyncio.Event()
        self.resume = asyncio.Event()

    async def engine(self, *args):
        reader, writer = await super().engine(*args)
        if self.arrived.is_set():
            return reader, writer
        # Stage a validated response in the fake backend. The actual pump
        # reaches its first read but cannot deliver bytes until explicitly released.
        read = reader.read

        async def first_byte(n):
            self.arrived.set()
            await self.resume.wait()
            return await read(n)

        reader.read = first_byte
        return reader, writer


async def boundary(lab, held_path, new_path, interval):
    lease = Lease(lab.api)
    with lease.inputs(interval):
        header, payload = request(held_path)
        head, body = request(new_path)
        delta = len(header) + len(payload) - len(head[:-2])
        wire = padded(header, max(-delta, 0)) + payload
        head = padded(head, max(delta, 0))
        assert len(wire) == len(head[:-2])
        first = await observed_request(lab, wire)
        await lab.arrived.wait()
        assert lab.events[-1] == "dispatch:" + held_path
        assert lab.events.count("admit") == int(held_path == f.CHAT)
        before = lab.events.copy()
        partial = await observed_request(lab, head[:-2])
        assert lab.events == before
        silent(partial)
        silent(first)
        await lease.lose_controller()
        await partial.send(head[-2:] + body)
        fresh = await lab.begin(head + body)
        for c in (partial, fresh):
            data = await c.recv()
            if interval is None:
                delivered(new_path, data)
            else:
                f.maintenance(data)
        if interval is None:
            assert lab.events.count("dispatch:" + new_path) == 2
        else:
            assert lab.events == before and lease.reads > 0
            lease.now = f.LEASE[1] - 1
            last = await lab.begin(head + body)
            denial = await last.recv()
            assert b"Retry-After: 1" in denial.split(b"\r\n")
            assert denial == data.replace(b"Retry-After: 7\r\n", b"Retry-After: 1\r\n")
            assert lab.events == before
            lease.now += 1
            recovered = await lab.begin(head + body)
            delivered(new_path, await recovered.recv())
            assert lease.published and lab.events.count("dispatch:" + new_path) == 1
        assert not lab.drained()
        silent(first)
        lab.resume.set()
        delivered(held_path, await first.recv())
        assert lab.events.count("dispatch:" + held_path) == 1
        assert lab.drained()


async def race(lab, path, interval, order):
    """Same full request, either side of the first marker lookup."""
    lease = Lease(lab.api)
    lease.publish_at = order
    wire = b"".join(request(path))
    with lease.inputs(interval):
        c = await lab.begin(wire)
        if order == "before":
            f.maintenance(await c.recv())
            assert not lab.events
        else:
            await lab.arrived.wait()
            silent(c)
            assert lab.events[-1] == "dispatch:" + path
            before = lab.events.copy()
            other = await lab.begin(wire)
            f.maintenance(await other.recv())
            assert lab.events == before
            lab.resume.set()
            delivered(path, await c.recv())
            after = lab.events.copy()
            following = await lab.begin(wire)
            f.maintenance(await following.recv())
            assert lab.events == after and lab.events.count("dispatch:" + path) == 1
        assert lease.published and lease.reads > 0 and lab.drained()


async def upload(lab, path, interval):
    # No Expect and no interim response. The body is still incomplete when
    # the handler has already made its one decision for this specific request.
    lease = Lease(lab.api)
    head, body = request(path)
    entered = asyncio.Event()
    real = lab.gateway._read_body

    async def read(reader, initial, length):
        if not entered.is_set():
            assert len(initial) < length == len(body)
            entered.set()
        return await real(reader, initial, length)

    with lease.inputs(interval), patch.object(lab.gateway, "_read_body", read):
        conn = await lab.begin(head + body[:1])
        await entered.wait()
        silent(conn)
        assert not lab.events
        lease.published = True
        fresh = await lab.begin(head + body)
        f.maintenance(await fresh.recv())
        assert not lab.events
        await conn.send(body[1:])
        delivered(path, await conn.recv())
        assert lab.events.count("dispatch:" + path) == 1 and lab.drained()


async def separate_controls(lab, interval):
    """What if the candidate were enabled alongside the unmodified WINDOW1 post?"""
    source = Path(__file__).parents[1] / "local13/pair8/window.py"
    raw = source.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "c566cd5a6782733d56f9724eddcd1ab33038e9222e081c5301314ae39ce2898d"
    )
    spec = importlib.util.spec_from_file_location("window_fixture", source)
    hooks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hooks)
    lease = Lease(lab.api)
    rows = {"entry": {"start": f.TIME}, "plan": {"issue": "fixture"}}
    tables = {"fixture"}

    def command(*args):
        assert args == ("mock", "delete", "table", "ip", "fixture")
        tables.remove("fixture")

    class VerificationUnavailable(Exception):
        pass

    def unavailable(plan):
        assert plan == rows["plan"] and not tables and "opened" in rows
        raise VerificationUnavailable

    with (
        lease.inputs(interval),
        patch.multiple(
            hooks,
            have=rows.__contains__,
            record=rows.__setitem__,
            read=rows.__getitem__,
            now=lambda: lease.now,
            table=lambda issue: issue,
            present=tables.__contains__,
            NFT="mock",
            command=command,
            validate=lambda plan: None,
            site=unavailable,
        ),
    ):
        await lease.lose_controller()
        try:
            hooks.post("fixture")
        except VerificationUnavailable:
            pass
        else:
            raise AssertionError("no independent return path")
        assert "closing" in rows and "done" not in rows and not tables
        # The old assertion of table removal does not retire the other lease.
        wire = b"".join(request("/health"))
        blocked = await lab.begin(wire)
        f.maintenance(await blocked.recv())
        assert not lab.events and lease.published
        lease.now = f.LEASE[1]
        reopened = await lab.begin(wire)
        delivered("/health", await reopened.recv())
        assert lab.events == ["dispatch:/health"] and lab.drained()


async def run(old, new):
    assert not hasattr(old, "_maintenance_interval")
    interval = new._maintenance_interval  # capture before the lab stubs it
    for api in (old, new):
        assert api.GET_ROUTES == frozenset(ROUTES[:2])
        assert (api.TOKENIZE_PATH, api.CHAT_PATH) == ROUTES[2:]
        print("candidate" if api is new else "current")
        for i, held in enumerate(ROUTES):
            late = ROUTES[(i + 1) % len(ROUTES)]
            check = interval if api is new else None
            await Delayed(api).exercise(
                bind(boundary, held_path=held, new_path=late, interval=check)
            )
            result = "503 503 503 200" if check else "200 200 - -"
            print("held", held, "200+EOF", "late/fresh/end-1/end", late, result)
    for path in ROUTES:
        for order in ("before", "after"):
            await Delayed(new).exercise(
                bind(race, path=path, interval=interval, order=order)
            )
        print("publish before/after lookup", path, "503 / 200+EOF with next 503")
    for path in ROUTES[2:]:
        await f.Lab(new).exercise(bind(upload, path=path, interval=interval))
        print("partial body after decision", path, "200+EOF fresh 503")

    await f.Lab(new).exercise(bind(separate_controls, interval=interval))
    print(
        "original post + independent marker: table gone, no done, 503 until expiry, then 200"
    )


if __name__ == "__main__":
    if not (
        __debug__
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
    ):
        raise RuntimeError("run in isolated mode with -IBS")
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path, required=True)
    args = parser.parse_args()
    sys.addaudithook(f.guard)
    old, new, _ = f.fixtures(args.fixtures.resolve())
    asyncio.run(run(old, new))
    assert f.COUNTS["blocked"] == 0 and f.COUNTS["unix"] > 0
    print(
        "AF_UNIX sockets",
        f.COUNTS["unix"],
        "unexpected operations",
        f.COUNTS["blocked"],
    )
