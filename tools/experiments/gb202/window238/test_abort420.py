# SPDX-License-Identifier: MIT
"""Socket-free regression for the exact serial handler. No site initialization."""

import ast
import asyncio
from hashlib import sha256
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import runpy
from types import SimpleNamespace
import unittest
from urllib.parse import urlsplit


HERE = Path(__file__).parent
directory = os.getenv("ABORT420_FIXTURES")
build = runpy.run_path(str(HERE / "abort420.py"))
original = runpy.run_path(str(HERE / "gateway.py"))


def pinned(name, digest):
    data = (Path(directory) / name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"unexpected fixture {name}")
    return data


def fixture(program):
    # Use only the pinned fixture's offline handler extraction, never the
    # gateway's module initialization or the fixture's command-line loader.
    wire = pinned("pair_wire.py", "f4b42346977ed450eda83566d08281f1d9449e0c863d27fd6f9adeb7ed8c1267")
    harness = pinned("test_handler.py", "c1dbe2d836c8325f97c82f81b4603bf669379da95bcefe476417a150fbf1e47d")
    scope = dict(globals(), __name__="fixture", source=program.decode())
    exec(wire, scope)
    exec(harness[harness.index(b"BOOT = b"):], scope)
    return SimpleNamespace(**scope)


class Builder(unittest.TestCase):
    def test_require_base(self):
        for other in (None, b"", bytearray(), "pass", b"pass"):
            with self.assertRaises(ValueError):
                build["transform"](other)


if directory:
    base = original["transform"](pinned("candidate.py", original["BASE_SHA256"]))
    candidate = build["transform"](base)
    old = fixture(base)
    new = fixture(candidate)
    # Include the unchanged authorization, freshness and delivery tests.
    Harness = new.Handler
else:
    Harness = unittest.TestCase

@unittest.skipUnless(directory, "set ABORT420_FIXTURES to the private GATEWAY102 directory")
class Cancellation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.attach(new)

    def attach(self, module):
        self.case = module.Handler()
        self.case.setUp()
        self.g, self.a, self.r = self.case.g, self.case.a, self.case.r

    def snapshot(self):
        return self.a.snapshot(self.r.interval, len(self.g.pending_completions))

    async def eof(self, stream):
        # Keep the header and its positive Content-Length.
        stream.body = b""
        await self.g.handle(stream, stream)
        self.assertEqual(stream.writes[0], new.INTERIM)
        self.assertEqual(stream.sent, [])

    async def assert_unknown(self):
        self.assertEqual((self.a.unknown, self.a.completed, self.a.cancelled), (4, 17, 0))
        self.assertFalse(self.a.live)
        self.assertNotIn("cancelled_slot", self.snapshot())
        self.r.wire(active=1)
        await self.case.reject(1)

    def test_exact_input_and_output(self):
        self.assertEqual(sha256(candidate).hexdigest(), build["RESULT_SHA256"])
        for other in (candidate, base + b"\n", bytearray(base)):
            with self.assertRaises(ValueError):
                build["transform"](other)

    async def test_old_handler_blocks_q(self):
        self.attach(old)
        self.r.wire()
        await self.eof(old.Stream(0))
        self.assertEqual((self.a.unknown, self.a.completed), (4, 17))
        self.r.wire(active=1)
        await self.case.reject(1)

    async def test_cancel_once_then_q(self):
        raw = self.r.wire()
        before = self.snapshot()
        self.assertNotIn("cancelled", before)
        observations = []
        def retire():
            observations.append(self.snapshot())
            self.r.raw = None
        await self.eof(new.Stream(0, change=retire))
        self.assertEqual(observations, [dict(before, admitted=21, active=1)])
        slot = sha256(json.dumps(raw.decode("ascii")).encode()).hexdigest()
        after = dict(before, admitted=21, cancelled=1, cancelled_slot=slot)
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(list(self.g.control_slot.spent), [new.RID[0].encode()])
        self.r.wire()
        await self.case.reject(0)
        self.r.now += 3_100_000_000
        self.r.wire(active=1)
        await self.case.send(1)
        await self.case.reject(1)
        self.assertEqual(self.snapshot(), dict(after, admitted=22, completed=18, refused=2))
        self.r.interval = None
        await self.case.send(0, label=False)
        self.assertEqual(self.snapshot(), dict(after, interval=None, revision=2,
                                              admitted=23, completed=19, refused=2))

    async def test_next_window_carries_count_and_replaces_digest(self):
        self.r.wire()
        await self.eof(new.Stream(0))
        first = self.snapshot()
        self.r.wire(active=1)
        await self.case.send(1)
        self.r.interval = None
        self.snapshot()
        self.r.interval = (new.END, new.END + 120_000_000_000)
        self.r.now = new.END + 1_000_000
        before = self.snapshot()
        self.assertEqual(before["cancelled_slot"], first["cancelled_slot"])

        def publish(i):
            rows = [(new.PEER[n] if n == i else 0, new.RID[n], len(new.BODY[n]),
                     self.r.now if n == i else 0, new.DIG[n]) for n in range(2)]
            self.r.raw = new.control_record("serial", new.BOOT, new.GEN, before["revision"],
                                            self.r.interval, new.HOST, new.PORT, rows)

        publish(0)
        digest = sha256(json.dumps(self.r.raw.decode("ascii")).encode()).hexdigest()
        self.assertNotEqual(digest, first["cancelled_slot"])
        await self.eof(new.Stream(0))
        self.assertEqual(self.snapshot(), dict(before, admitted=23, cancelled=2,
                                              cancelled_slot=digest))
        publish(1)
        await self.case.send(1)
        self.assertEqual(self.snapshot(), dict(before, admitted=24, cancelled=2,
                                              completed=19, cancelled_slot=digest))

    async def test_changed_plan_does_not_inherit_the_cancelled_slot(self):
        self.r.wire()
        await self.eof(new.Stream(0))
        self.r.wire(active=1, alt=True)
        await self.case.reject(1)
        self.assertTrue(self.g.control_slot.failed)

    async def test_every_partial_prefix_stays_unknown(self):
        for size in range(1, len(new.BODY[0])):
            with self.subTest(size=size):
                self.attach(new)
                self.r.wire()
                stream = new.Stream(0)
                data = iter([stream.data, new.BODY[0][:size], b""])
                async def read(n):
                    return next(data)
                stream.read = read
                await self.eof(stream)
                await self.assert_unknown()

    async def test_failure_after_continue_stays_unknown(self):
        for err in (ConnectionResetError, asyncio.TimeoutError, asyncio.CancelledError):
            with self.subTest(error=err):
                self.attach(new)
                self.r.wire()
                def fail():
                    raise err()
                stream = new.Stream(0, change=fail)
                if err is asyncio.CancelledError:
                    with self.assertRaises(err):
                        await self.g.handle(stream, stream)
                else:
                    await self.g.handle(stream, stream)
                self.assertEqual(stream.writes, [new.INTERIM])
                self.assertFalse(stream.sent)
                await self.assert_unknown()

    async def test_no_continue_no_cancel(self):
        self.r.wire()
        stream = new.Stream(0)
        async def fail():
            raise ConnectionResetError
        stream.drain = fail
        await self.eof(stream)
        await self.assert_unknown()

    async def test_close_failure(self):
        self.r.wire()
        await self.eof(new.Stream(0, close_error=True))
        await self.assert_unknown()

    async def test_binding_must_still_match_at_cleanup(self):
        changes = {
            "generation": lambda: setattr(self.g, "generation", "f" * 32),
            "revision": lambda: self.a.observe(None),
            "interval": lambda: setattr(self.r, "interval", (new.START, new.END + 1)),
            "pending": lambda: self.g.pending_completions.update(other=True),
            "token": lambda: self.g.control_slot.spent.update({new.RID[0].encode(): object()}),
            "marker": lambda: setattr(self.g.control_slot, "marker", None),
            "slot": lambda: setattr(self.g.control_slot, "failed", True),
        }
        for field, change in changes.items():
            with self.subTest(field=field):
                self.attach(new)
                self.r.wire()
                stream = new.Stream(0)
                async def wait_closed():
                    change()
                stream.wait_closed = wait_closed
                await self.eof(stream)
                self.r.interval = new.INTERVAL
                self.g.generation = new.GEN
                self.g.pending_completions.clear()
                await self.assert_unknown()

    async def test_parallel_and_second_serial_are_excluded(self):
        self.r.wire(mode="parallel")
        await self.eof(new.Stream(0))
        await self.assert_unknown()
        self.attach(new)
        self.r.wire()
        await self.case.send(0)
        self.r.wire(active=1)
        await self.eof(new.Stream(1))
        self.assertEqual((self.a.admitted, self.a.unknown, self.a.completed), (22, 4, 18))
        self.assertNotIn("cancelled", self.snapshot())
        await self.case.reject(1)

    async def test_ordinary_unchanged(self):
        self.r.interval = None
        stream = new.Stream(0, label=False)
        await self.eof(stream)
        current = stream.writes, self.snapshot()
        self.attach(old)
        self.r.interval = None
        stream = old.Stream(0, label=False)
        await self.eof(stream)
        self.assertEqual(current, (stream.writes, self.snapshot()))

    async def test_unchanged_aggregate_for_normal_pair(self):
        self.r.wire()
        await self.case.send(0)
        self.r.wire(active=1)
        await self.case.send(1)
        self.assertEqual(self.snapshot(), dict(interval=new.INTERVAL, revision=1, admitted=22,
                                               active=0, completed=19, unknown=3, refused=0, pending=0))


if __name__ == "__main__":
    unittest.main()
