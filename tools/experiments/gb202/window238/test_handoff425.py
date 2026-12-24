# SPDX-License-Identifier: MIT
"""Offline checks. WINDOW238_GATEWAY_SOURCE points to candidate.py beside pair_wire.py.
HANDOFF425_CLIENT_SOURCE points to the pinned B64 transport. No network or site calls.
"""
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call


HERE = Path(__file__).parent
build = runpy.run_path(str(HERE / "handoff425.py"))
GATEWAY = os.getenv("WINDOW238_GATEWAY_SOURCE")
CLIENT = os.getenv("HANDOFF425_CLIENT_SOURCE")
NS = 10**9
STAMP = 21 * NS
CUT = STAMP + 10 * NS
RID = "1" * 32


class Build(unittest.TestCase):
    def test_pins(self):
        for name in ("gateway", "pair_wire", "client"):
            for bad in (None, "pass", b"pass", bytearray(), b"stamp + 3_000_000_000"):
                with self.assertRaises(ValueError):
                    build[name](bad)

    def test_exact_change(self):
        before = b"until = stamp + 3_000_000_000\nother = 3_000_000_000"
        after = b"until = stamp + 10_000_000_000\nother = 3_000_000_000"
        pins = (sha256(before).hexdigest(), sha256(after).hexdigest())
        self.assertEqual(build["_extend"](before, *pins, b"stamp", 1), after)
        with self.assertRaises(ValueError):
            build["_extend"](before, *pins, b"stamp", 2)
        with self.assertRaises(ValueError):
            build["_extend"](before, pins[0], pins[0], b"stamp", 1)


@unittest.skipUnless(GATEWAY, "set WINDOW238_GATEWAY_SOURCE")
class Gateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(GATEWAY)
        cls.stock = runpy.run_path(str(HERE / "gateway.py"))["transform"](source.read_bytes())
        temp = runpy.run_path(str(HERE / "abort420.py"))["transform"](cls.stock)
        cls.image = build["gateway"](temp)
        # Extract just the admission and control functions. No gateway initialization.
        wanted = {"Admission", "ControlSlot", "_pair_binding", "_trial_binding", "_trial_current"}
        nodes = [f for f in ast.parse(cls.image).body
                 if isinstance(f, (ast.ClassDef, ast.FunctionDef)) and f.name in wanted]
        cls.code = compile(ast.Module(nodes, []), "<gateway>", "exec")
        wire = build["pair_wire"](source.with_name("pair_wire.py").read_bytes())
        ns = {}
        exec(wire, ns)
        cls.record = staticmethod(ns["control_record"])

    def setUp(self):
        self.now = STAMP
        self.boot = b"00000000-0000-0000-0000-000000000001"
        self.interval = (STAMP - NS, CUT + 1)
        self.ns = dict(re=re, json=json, _maintenance_interval=lambda: self.interval,
                       time=SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda _: self.now),
                       _trial_read=lambda: self.raw, header_values=lambda *_: [RID.encode()],
                       BOOT_ID_FILE=SimpleNamespace(read_bytes=lambda: self.boot))
        exec(self.code, self.ns)
        self.gw = SimpleNamespace(generation="f"*32, control_slot=self.ns["ControlSlot"](),
                                  admission=self.ns["Admission"](), pending_completions=[])
        self.writer = SimpleNamespace(get_extra_info=lambda key:
                                      ("127.0.0.1", 8070 if key == "sockname" else 9000))
        self.raw = self.encode()

    def encode(self, mode="serial"):
        parallel = mode == "parallel"
        return self.record(mode, self.boot, self.gw.generation, 1, self.interval, "127.0.0.1", 8070,
                           [(9000, RID, 32, STAMP, "a"*64),
                            (9001 if parallel else 0, "2"*32, 32, STAMP if parallel else 0, "b"*64)])

    def bind(self):
        return self.ns["_trial_binding"](self.gw, self.writer, None, 32, self.interval, 1)

    def test_reject_stock_and_reapplication(self):
        for image in (self.stock, self.image):
            with self.assertRaises(ValueError):
                build["gateway"](image)

    def test_exact_clock_boundary(self):
        single = (b"live19 %s %s 1 %d %d 127.0.0.1 8070 9000 %s 32 %d %s\n" %
                  (self.boot, self.gw.generation.encode(), *self.interval, RID.encode(), STAMP, b"a"*64))
        for self.raw in (self.encode(), self.encode("parallel"), single):
            for self.now in (STAMP, STAMP + 3*NS, STAMP + 4*NS, CUT - 1):
                self.assertEqual(self.bind()[1], CUT)
            for self.now in (STAMP - 1, CUT, CUT + 1):
                self.assertIsNone(self.bind())

    def test_window_must_outlast_marker(self):
        self.interval = self.interval[0], CUT
        with self.assertRaises(ValueError):
            self.encode()
        # Even a record produced by an old writer must fail this check.
        self.raw = self.raw.replace(str(CUT + 1).encode(), str(CUT).encode())
        self.assertIsNone(self.bind())

    def test_revocation_and_spent_slot(self):
        slot, admission = self.gw.control_slot, self.gw.admission
        bound = self.bind()

        def decide():
            return slot.decide(admission, lambda: (self.interval, b"closed"), pending=0,
                               match=lambda *_: bound[4:])

        token, refusal = decide()
        self.assertIsNone(refusal)
        current = self.ns["_trial_current"]
        self.assertTrue(current(bound, self.gw, token))
        self.raw = None
        self.assertFalse(current(bound, self.gw, token))
        cancelled = slot.first_serial_eof(self.gw, token, bound, self.gw.generation)
        self.assertIsNotNone(cancelled)
        admission.finish(token, False, cancelled)
        self.assertEqual(decide(), (None, b"closed"))
        self.assertEqual((admission.admitted, admission.cancelled, admission.completed), (1, 1, 0))

    def test_expiry_preserves_accepted_work(self):
        bound = self.bind()
        admission = self.gw.admission
        token, _ = self.gw.control_slot.decide(admission, lambda: (self.interval, b"closed"),
                                              pending=0, match=lambda *_: bound[4:])
        self.now = CUT
        self.assertFalse(self.ns["_trial_current"](bound, self.gw, token))
        self.assertEqual(admission.live, {token})
        admission.finish(token, True)
        self.assertEqual(admission.completed, 1)


@unittest.skipUnless(CLIENT, "set HANDOFF425_CLIENT_SOURCE")
class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {}
        exec(build["client"](Path(CLIENT).read_bytes()), cls.ns)

    def attempt(self, ready, approved=True, marker=CUT, deadline=CUT + NS):
        # The fake peer closes after the body. Only test handoff and deadline
        # selection here, without fabricating a successful model response.
        sock = Mock()
        sock.recv.side_effect = [self.ns["INTERIM"], b""]
        body = json.dumps(dict(request_id=RID, stream=True, max_tokens=192,
                               stream_options=dict(include_usage=True, continuous_usage_stats=True))).encode()
        headers = (b"POST /v1/chat/completions HTTP/1.1\r\nX-Neuro-Trial: live19\r\n"
                   b"X-Request-ID: %s\r\nExpect: 100-continue\r\nConnection: close\r\n"
                   b"Content-Length: %d\r\nContent-Type: application/json\r\n\r\n" % (RID.encode(), len(body)))
        now = STAMP

        def permission(stamp):
            nonlocal now
            now = ready
            return approved

        with self.assertRaises(self.ns["ExchangeError"]) as failure:
            self.ns["exchange"](sock, headers, body, RID, 192, deadline, permission,
                                marker_until_ns=marker, clock=lambda: now)
        sock.close.assert_called_once_with()
        return failure.exception.result, sock.sendall.call_args_list, headers, body

    def test_send_immediately_after_continue(self):
        for when in (STAMP, STAMP + 3*NS, STAMP + 4*NS, CUT - 1):
            evidence, sent, head, body = self.attempt(when)
            self.assertEqual(sent, [call(head), call(body)])
            self.assertEqual(evidence["sent_ns"], when)
            self.assertEqual(evidence["error"], "short_header")

    def test_deny_late_revoked_or_overlong(self):
        for now, options, reason in ((CUT, {}, "timeout"),
                                     (STAMP, dict(approved=False), "hold"),
                                     (STAMP + 4*NS, dict(deadline=STAMP + 4*NS), "timeout"),
                                     (STAMP, dict(marker=CUT + 1), "marker")):
            evidence, sent, head, _ = self.attempt(now, **options)
            self.assertEqual(evidence["error"], reason)
            self.assertEqual(sent, [] if reason == "marker" else [call(head)])


if __name__ == "__main__":
    unittest.main()
