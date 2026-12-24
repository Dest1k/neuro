# SPDX-License-Identifier: MIT
"""Offline tests with an optional HANDOFF425_LIVE_ROOT containing the sealed sources."""

from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch


operator = runpy.run_path(str(Path(__file__).with_name("operator425.py")))
ROOT = os.getenv("HANDOFF425_LIVE_ROOT")
NS = 10**9
STAMP = 60 * NS
CUT = STAMP + 10 * NS
CID, INV = "a"*64, "b"*32


def pinned(path, digest):
    source = path.read_bytes()
    if sha256(source).hexdigest() != digest:
        raise ValueError("unexpected fixture " + path.name)
    return source


class Builder(unittest.TestCase):
    def test_incomplete_or_invalid_sources(self):
        for bad in (None, {}, {"a": "x"}, {"": b""}, {"probe415": b"pass"}):
            with self.assertRaises(ValueError):
                operator["transform"](bad)


@unittest.skipUnless(ROOT, "set HANDOFF425_LIVE_ROOT")
class Operator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(ROOT)
        stock = root / "sol-auto-20261218-r1/authority64/local13/live19/scale26/stock397"
        compose = stock / "unchanged422/compose422.py"
        ns = {"__file__": str(compose)}
        exec(pinned(compose, "771b05bb49060c276f1fa90a42e4da0d7c129643866666e5b196e8053839243c"), ns)
        cls.source = ns["operator"]()
        cls.source.update(client=(stock.parent / "b64/release/client.py").read_bytes(),
                          slot415=(stock / "slot415.py").read_bytes(),
                          pair_wire=(root / "astra-scale26-gateway102/pair_wire.py").read_bytes())
        cls.capture = (stock / "capture417/files417.py").read_bytes()
        cls.result = operator["transform"](cls.source)
        cls.guard = pinned(root / "astra-service414/pin_guard.py",
                           "e43219ecbb55193abe89d0b9af116fb2682ac28b86c9356fe0c84319937af434")

    def test_exact_bundle_and_rollback(self):
        self.assertEqual(operator["digest"](self.source), operator["BASE_SHA256"])
        self.assertEqual(operator["digest"](self.result), operator["RESULT_SHA256"])
        self.assertEqual(operator["transform"](dict(self.source, files417=self.capture)), self.result)
        for bad in (self.result, dict(self.source, permit421=self.result["permit421"]),
                    dict(self.source, bridge419=self.source["bridge419"] + b"\n")):
            with self.assertRaises(ValueError):
                operator["transform"](bad)
        self.assertIn(b'1f288701ea0025ff34cb58a656b11ba8f962cf7957d54a4b54d5595568f17ba1',
                      self.result["rollback420"])
        for name in ("bridge419", "site415", "resident420"):
            self.assertIn(operator["TEMPORARY"].encode(), self.result[name])
        for name in ("access415", "guardian415", "responder422", "route422", "withdrawal423"):
            self.assertEqual(self.result[name], self.source[name])

    def setUp(self):
        # Use the actual slot, permission, ledger and client in a private directory.
        self.enterContext(patch.dict(sys.modules))
        for name in ("pin_guard", "client", "probe415", "files417", "guardian415", "permit421",
                     "withdrawal423", "pair_wire", "status420", "gateway_witness3", "control_witness",
                     "slot415"):
            module = sys.modules[name] = ModuleType(name)
            exec(self.guard if name == "pin_guard" else self.result[name], module.__dict__)
        self.pin, self.client, self.permit = (sys.modules[n] for n in ("pin_guard", "client", "permit421"))
        self.files, slot, probe = (sys.modules[n] for n in ("files417", "slot415", "probe415"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = sys.modules["guardian415"].Ledger(root)
        slot.CONTROL = root / "control"
        # Bypass the root ownership requirement only for this test's local file.
        slot.owned = lambda path, inode, raw: path.stat().st_ino == inode and path.read_bytes() == raw
        self.now = STAMP
        slot.clock = lambda: self.now
        p = self.probe = probe.Probe.__new__(probe.Probe)
        p.used, p.front, p.client = set(), ("127.0.0.1", 30000), self.client
        p.prepared = (b'{"stream":true,"max_tokens":192,"stream_options":'
                      b'{"include_usage":true,"continuous_usage_stats":true}}')
        p.activation = Mock(return_value=1)
        p.held = Mock(return_value=1)
        p.h = MagicMock()
        p.h.b.gate = "127.0.0.1:30000"
        p.h.ac.g.load_key.return_value = b"fixture"
        probe.profiles = Mock()
        p.connect = MagicMock()
        self.sock = p.connect.return_value.__enter__.return_value
        self.sock.getsockname.return_value = (p.front[0], 50000)
        self.sock.getpeername.return_value = p.front
        p.transport, p.clock, p.protect = self.transport, slot.clock, Mock(return_value=True)
        self.parent = Mock()
        self.parent.send.return_value = 1

    def prepare(self, cutoff):
        slot, p = sys.modules["slot415"], self.probe
        self.op = dict(boot="a"*32, plans={"OBS": p.plan("1"*32), "Q": p.plan("2"*32)},
                       pins={"OBS": dict(cid=CID)}, cutoff=cutoff)
        self.log.once("operation", self.op)
        self.log.once("armed", dict(seal=self.pin.digest(self.op)))
        drain = SimpleNamespace(lease=(STAMP-NS, STAMP+100*NS), generation="d"*32,
                                last=dict(revision=2, admitted=0, active=0, pending=0))
        p.slot = slot.Serial(self.log, self.op, p, drain, p.protect)
        p.slot.service = drain
        self.spent = slot.Spent(self.log, p)

    def transport(self, client, sock, headers, data, rid, marker, deadline, authorize, protect, clock):
        self.assertEqual(marker, CUT)
        self.assertEqual(deadline, min(self.until, STAMP + 20*NS))
        self.now = self.ready
        pair = SimpleNamespace(op=self.op, log=self.log, protect=protect)
        grant = self.grant = self.permit.Grant(pair, authorize, marker, clock)

        def permission(t):
            grant(t)
            self.before_issue()
            grant.issue(self.parent)
            return True

        # No client process or model. Synthetic EOF immediately after a body
        # makes the exchange fail without crediting a fabricated reply.
        sock.recv.side_effect = [client.INTERIM, b""]
        with self.assertRaises(client.ExchangeError) as fail:
            client.exchange(sock, headers, data, rid, 192, deadline - NS, permission,
                            marker_until_ns=marker, clock=clock)
        self.error = fail.exception.result["error"]
        if self.error != "short_header":
            raise fail.exception
        return dict(rid=rid, code=1)

    def attempt(self, ready, before_issue=lambda: None, until=STAMP+60*NS, cutoff=STAMP+90*NS):
        self.prepare(cutoff)
        self.ready, self.before_issue, self.until = ready, before_issue, until
        return self.spent("OBS", CID, INV, until, self.op["plans"]["OBS"], lambda *_: True)

    def test_exec_pins(self):
        for name in ("probe415", "client"):
            self.assertEqual(self.files.HASHES[name], sha256(self.result[name]).hexdigest())
        with tempfile.TemporaryDirectory() as d:
            self.files.stage(d, {k: self.result[k] for k in self.files.HASHES})
            for name in self.files.HASHES:
                self.assertEqual(self.files.read(d, name)[1], self.result[name])

    def test_approval_and_single_send(self):
        self.attempt(STAMP + 4*NS)
        self.parent.send.assert_called_once_with(b"B")
        self.assertEqual(self.sock.sendall.call_count, 2)
        self.assertEqual(self.log.read("body-obs")["at"], STAMP + 4*NS)
        self.assertTrue(self.log.has("retired-obs"))
        self.assertFalse(self.log.has("accepted-obs"))
        with self.assertRaises(self.pin.Refused):
            self.grant.issue(self.parent)
        self.parent.send.assert_called_once_with(b"B")

    def test_last_nanosecond_and_shorter_reply_budget(self):
        self.attempt(CUT - 1, until=CUT + 9*NS)
        self.parent.send.assert_called_once_with(b"B")

    def test_marker_expiry_at_client_entry(self):
        with self.assertRaisesRegex(self.client.ExchangeError, "marker"):
            self.attempt(CUT)
        self.sock.sendall.assert_not_called()
        self.parent.send.assert_not_called()

    def test_no_room_for_exit(self):
        with self.assertRaisesRegex(ValueError, "short window"):
            self.attempt(STAMP + NS, until=CUT + NS)
        self.assertFalse(self.log.has("slot-obs"))
        self.parent.send.assert_not_called()

    def test_lost_protection_after_continue(self):
        with self.assertRaisesRegex(self.client.ExchangeError, "hold_check"):
            self.attempt(STAMP + 3*NS, lambda: setattr(self.probe.protect, "return_value", False))
        self.parent.send.assert_not_called()
        self.sock.sendall.assert_called_once()

    def test_exact_issue_cutoff(self):
        with self.assertRaisesRegex(self.client.ExchangeError, "hold_check"):
            self.attempt(STAMP + 4*NS, cutoff=STAMP + 4*NS)
        self.parent.send.assert_not_called()
        self.sock.sendall.assert_called_once()

    def test_expiry_after_continue(self):
        with self.assertRaisesRegex(self.client.ExchangeError, "hold_check"):
            self.attempt(CUT-1, lambda: setattr(self, "now", CUT))
        self.parent.send.assert_not_called()
        self.sock.sendall.assert_called_once()

    def test_withdrawn_before_issue(self):
        def withdraw():
            self.permit.withdraw(self.log)
            self.log.once("trigger", dict(at=self.now, seal=self.pin.digest(self.op), reason="return"))
            sys.modules["withdrawal423"].commit(self.log)
            self.grant.pair.service = SimpleNamespace(_read=lambda: ({}, self.now, self.now))

        with self.assertRaisesRegex(self.client.ExchangeError, "hold_check"):
            self.attempt(STAMP + 5*NS, withdraw)
        self.assertFalse(self.grant.attempted)
        self.assertIsNotNone(self.grant.failure)
        self.parent.send.assert_not_called()
        self.sock.sendall.assert_called_once()


if __name__ == "__main__":
    unittest.main()
