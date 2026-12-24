# SPDX-License-Identifier: MIT
"""Synthetic timing and notice checks. The local gateway fixture is optional."""
import ast
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


_spec = importlib.util.spec_from_file_location("window238_gateway", Path(__file__).with_name("gateway.py"))
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

NS = 10**9
START = 17 * NS
END = START + 900 * NS + 1
FIXTURE = os.getenv("WINDOW238_GATEWAY_SOURCE")


class Generator(unittest.TestCase):
    def test_requires_exact_source(self):
        for source in (None, "", b"", b"pass", bytearray(), b" <= 125:\n"):
            with self.assertRaises(ValueError):
                gateway.transform(source)

    def test_synthetic_limits(self):
        # A tiny independent fixture exercises the two edits without site files.
        sample = (
            b"def check(start, end, t):\n"
            b"    n = (end - t + 999999999) // 1000000000\n"
            b"    if 1 <= n <= 125:\n"
            b"        if start <= t < end and end - start <= 125_000_000_000:\n"
            b"            return n\n"
        )
        for bad in (sample * 2, sample.replace(b"125:", b"126:"),
                    sample.replace(b"125_", b"126_")):
            with self.assertRaises(ValueError):
                gateway._remove_caps(bad)
        ns = {}
        exec(gateway._remove_caps(sample), ns)
        check = ns["check"]
        for seconds in (1, 125, 126, 300, 3600, 100000):
            end = START + seconds * NS
            self.assertEqual(check(START, end, START), seconds)
            self.assertEqual(check(START, end, end - 1), 1)
            self.assertIsNone(check(START, end, START - 1))
            self.assertIsNone(check(START, end, end))
        self.assertEqual(check(START, END, START), 901)


@unittest.skipUnless(FIXTURE, "set WINDOW238_GATEWAY_SOURCE to the private base file")
class Gateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = Path(FIXTURE).read_bytes()
        cls.candidate = gateway.transform(cls.original)
        # Never execute module initialization, import site code or use real files
        # for the marker, message, boot clock or request state.
        wanted = {"_maintenance_interval", "_notice_response", "_notice_text",
                  "_admission_decision", "Admission", "ControlSlot", "_trial_current"}
        nodes = [node for node in ast.parse(cls.candidate).body
                 if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted]
        if len(nodes) != len(wanted) or {node.name for node in nodes} != wanted:
            raise ValueError("unexpected gateway fixture")
        cls.code = compile(ast.Module(nodes, []), "<gateway-fixture>", "exec")

    def setUp(self):
        self.now = START
        self.boot = b"00000000-0000-0000-0000-000000000001"
        self.meta = dict(st_uid=0, st_gid=0, st_mode=stat.S_IFREG | 0o600, st_nlink=1)
        self.files = {}
        self.bind(END)
        fake_os = SimpleNamespace(
            O_RDONLY=0, O_NONBLOCK=1, O_NOFOLLOW=2,
            open=lambda key, flags: key, close=lambda fd: None,
            read=lambda fd, size: self.files[fd][:size],
            fstat=lambda fd: SimpleNamespace(st_size=len(self.files[fd]), **self.meta),
        )
        self.ns = dict(os=fake_os, stat=stat, re=re, json=json,
                       time=SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda _: self.now),
                       MAINTENANCE_FILE=0, NOTICE_FILE=1, DEFAULT_NOTICE="default",
                       BOOT_ID_FILE=SimpleNamespace(read_bytes=lambda: self.boot + b"\n"))
        exec(self.code, self.ns)

    def bind(self, end, *, notice=True):
        self.files[0] = b"scheduled_maintenance %s %d %d\n" % (self.boot, START, end)
        if notice:
            self.files[1] = self.files[0] + "Регламентные работы\n".encode()

    def test_exact_diff_and_rejection(self):
        self.assertEqual(sha256(self.candidate).hexdigest(), gateway.RESULT_SHA256)
        before, after = self.original.splitlines(True), self.candidate.splitlines(True)
        # No edits outside the notice and maintenance decision functions.
        self.assertEqual(before[:242], after[:242])
        self.assertEqual(before[243:251], after[243:251])
        self.assertEqual(before[252:274], after[252:274])
        self.assertEqual(before[276:295], after[276:295])
        self.assertEqual(self.original.split(b"def maintenance_reply()", 1)[1],
                         self.candidate.split(b"def maintenance_reply()", 1)[1])
        for bad in (self.candidate, self.original + b"\n", self.original[:-1]):
            with self.assertRaises(ValueError):
                gateway.transform(bad)
        with patch.object(gateway, "_remove_caps", return_value=self.original):
            with self.assertRaises(ValueError):
                gateway.transform(self.original)

    def test_503_and_exact_expiry(self):
        decision = self.ns["_admission_decision"]
        for end in (START + 125 * NS, START + 125 * NS + 1, END, 10**19 - 1):
            self.bind(end)
            for self.now in (START, START + 1, end - NS, end - 1):
                lease, reply = decision()
                self.assertEqual(lease, (START, end))
                head, body = reply.split(b"\r\n\r\n")
                self.assertTrue(head.startswith(b"HTTP/1.1 503 "))
                self.assertIn(b"Cache-Control: no-store", head.splitlines())
                retry = (end - self.now + NS - 1) // NS
                self.assertIn(b"Retry-After: %d" % retry, head.splitlines())
                self.assertIn(b"Content-Length: %d" % len(body), head.splitlines())
                self.assertEqual(json.loads(body)["error"]["message"], "Регламентные работы")
            for self.now in (START - 1, end, end + 1):
                self.assertEqual(decision(), (None, None))
        with self.assertRaises(ValueError):
            self.ns["_notice_response"]("closed", END, END)

    def test_invalid_marker_and_metadata(self):
        row = self.files[0]
        for bad in (b"", row[:-1], row + row, row.replace(self.boot, b"wrong"),
                    row.replace(self.boot, self.boot[:-1] + b"2"),
                    row.replace(str(START).encode(), b"0"), b"x" * 129):
            self.files[0] = bad
            self.assertIsNone(self.ns["_maintenance_interval"]())
        for bad_end in (START - 1, START, 10**19):
            self.bind(bad_end)
            self.assertIsNone(self.ns["_maintenance_interval"]())
        self.bind(END)
        for bad in (dict(st_uid=1), dict(st_gid=1), dict(st_nlink=2),
                    dict(st_mode=stat.S_IFREG | 0o644), dict(st_mode=stat.S_IFDIR | 0o600)):
            with patch.dict(self.meta, bad):
                self.assertIsNone(self.ns["_maintenance_interval"]())

    def changes(self, *intervals):
        # Exercise the real marker reader on each version, including its
        # clock and boot checks. Only the marker bytes change between reads.
        read = self.ns["_maintenance_interval"]
        versions = iter(intervals)

        def changing(**kwargs):
            interval = next(versions)
            if interval is None:
                self.files[0] = b""
            else:
                self.bind(interval[1], notice=False)
            return read(**kwargs)

        return patch.dict(self.ns, _maintenance_interval=changing)

    def test_change_in_flight(self):
        first, later = (START, END), (START, END + NS)
        decision = self.ns["_admission_decision"]
        for observations, expected in (((first, later, later), later),
                                       ((first, first, later), later),
                                       ((first, None), None), ((first, first, None), None)):
            self.bind(END)
            with self.changes(*observations):
                interval, reply = decision()
                self.assertEqual(interval, expected)
                if expected is None:
                    self.assertIsNone(reply)
                else:
                    self.assertEqual(json.loads(reply.split(b"\r\n\r\n")[1])["error"]["message"], "default")
                    self.assertIn(b"Retry-After: 902", reply.splitlines())

    def test_extension_on_last_read_never_reopens(self):
        first, later = (START, END), (START, END + 500 * NS)
        ledger = self.ns["Admission"]()
        active, _ = ledger.decide(lambda: (None, None))
        ledger.observe(first)
        revision = ledger.revision
        for observations in ((first, first, later), (later, later, later)):
            with self.changes(*observations):
                token, refusal = ledger.decide(self.ns["_admission_decision"])
            self.assertIsNone(token)
            self.assertIn(b"Retry-After: 1401", refusal.splitlines())
            self.assertEqual((ledger.interval, ledger.revision), (later, revision + 1))
            self.assertEqual(ledger.live, {active})
            self.assertEqual(ledger.admitted, 1)
        self.assertEqual(ledger.refused, 2)
        ledger.finish(active, True)
        self.assertEqual(ledger.completed, 1)

    def test_extension_on_last_read_does_not_transfer_slot(self):
        first, later = (START, END), (START, END + 500 * NS)
        ledger, slot = self.ns["Admission"](), self.ns["ControlSlot"]()
        decision = self.ns["_admission_decision"]
        token, _ = slot.decide(ledger, decision, pending=0, match=lambda *_: (b"m", b"first"))
        revision = ledger.revision
        match = Mock(return_value=(b"m", b"second"))
        with self.changes(first, first, later):
            second, refusal = slot.decide(ledger, decision, pending=0, match=match)
        self.assertIsNone(second)
        self.assertIn(b"Retry-After: 1401", refusal.splitlines())
        self.assertEqual((ledger.interval, ledger.revision), (later, revision + 1))
        self.assertEqual((ledger.admitted, ledger.refused, ledger.live), (1, 1, {token}))
        self.assertEqual(slot.spent, {b"first": token})
        match.assert_not_called()
        ledger.finish(token, True)

    def test_revision_and_accepted_work(self):
        ledger = self.ns["Admission"]()
        token, _ = ledger.decide(lambda: (None, None))

        def observe():
            return ledger.snapshot(self.ns["_maintenance_interval"](), 0)

        old = observe()
        self.bind(END + NS)
        new = observe()
        self.assertEqual(new["revision"], old["revision"] + 1)
        self.assertEqual(new, observe())
        for key in ("admitted", "completed", "active", "unknown", "refused"):
            self.assertEqual(new[key], old[key])
        self.assertEqual(new["active"], 1)
        ledger.finish(token, True)
        self.assertEqual(observe()["completed"], 1)
        self.now = END
        self.assertEqual(observe()["interval"], (START, END + NS))
        self.now += NS
        self.assertIsNone(observe()["interval"])

    def test_change_does_not_transfer_controls(self):
        state = SimpleNamespace(control_slot=self.ns["ControlSlot"](),
                                admission=self.ns["Admission"](), pending_completions=[])
        slot = state.control_slot
        decision = self.ns["_admission_decision"]
        token, refusal = slot.decide(state.admission, decision, pending=0,
                                     match=lambda *_: (b"example", b"first"))
        self.assertIsNone(refusal)
        current = self.ns["_trial_current"]
        bound = ((START, END), START + 3 * NS, None, b"example", b"example", b"first")
        self.ns["_trial_read"] = lambda: b"example"
        self.assertTrue(current(bound, state, token))
        self.bind(END + NS)
        self.assertFalse(current(bound, state, token))
        second, refused = slot.decide(state.admission, decision, pending=0,
                                      match=lambda *_: (b"example", b"second"))
        self.assertIsNone(second)
        self.assertTrue(refused.startswith(b"HTTP/1.1 503 "))
        self.assertEqual(len(slot.spent), 1)
        state.admission.finish(token, True)
        self.assertEqual(state.admission.completed, 1)


if __name__ == "__main__":
    unittest.main()
