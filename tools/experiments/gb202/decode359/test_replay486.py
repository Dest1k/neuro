# SPDX-License-Identifier: MIT
"""Isolated LOSSREPLAY486 ordering tests over local SOCK_SEQPACKET sockets.

The request is already sent before read_result is called.  No test starts a
thread, sleeps, waits on a network address, or uses real clock precision.
"""

from pathlib import Path
import socket
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from delivery486 import read_result


REQUEST = b"R\x00request"
F_PACKET = b"F\x00\xffresult\x80"
FAR_LIMIT_NS = 100_000_000


class ProtectionError(Exception):
    pass


class SteppingClock:
    """Monotonic fake nanosecond clock: advances on every read."""

    def __init__(self, start=0, step=1_000_000):
        self.now = start
        self.step = step

    def __call__(self):
        value = self.now
        self.now += self.step
        return value


class Telemetry:
    """Failure telemetry: one code, no data, deliberately truthy return."""

    def __init__(self):
        self.codes = []

    def __call__(self, code):
        self.codes.append(code)
        return True


class Invocation:
    def __init__(self, value, raised, codes):
        self.value = value
        self.raised = raised
        self.codes = codes

    @property
    def returned_f(self):
        return (self.raised is None and isinstance(self.value, bytes)
                and self.value.startswith(b"F"))


class ReplayBase(unittest.TestCase):
    def setUp(self):
        self.client, self.peer = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )
        self.addCleanup(self.client.close)
        self.addCleanup(self.peer.close)
        # The request has already been sent, and the peer has consumed it.
        self.client.send(REQUEST)
        self.assertEqual(self.peer.recv(4096), REQUEST)

    def invoke(self, *, limit_ns, protect, clock):
        telemetry = Telemetry()
        value = None
        raised = None
        try:
            value = read_result(
                self.client, limit_ns, protect, clock, telemetry
            )
        except Exception as exc:
            raised = exc
        for code in telemetry.codes:
            self.assertNotIsInstance(code, bool)
            self.assertIsInstance(code, (int, float, str))
        return Invocation(value, raised, telemetry.codes)

    def assert_no_retransmission(self):
        try:
            extra = self.peer.recv(4096, socket.MSG_DONTWAIT)
        except BlockingIOError:
            return
        self.assertEqual(extra, b"", "read_result retransmitted the request")

    def assert_packet(self, invocation):
        self.assertIsNone(invocation.raised)
        self.assertIs(type(invocation.value), bytes)
        self.assertEqual(invocation.value, F_PACKET)
        self.assert_no_retransmission()

    def assert_failure(self, invocation):
        self.assertFalse(invocation.returned_f)
        self.assertTrue(invocation.codes, "failure was not reported")
        self.assert_no_retransmission()


class Replay486Tests(ReplayBase):
    def test_f_ready_before_refusal_returns_packet(self):
        self.peer.send(F_PACKET)
        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=lambda: False,
            clock=SteppingClock(),
        )
        self.assert_packet(invocation)

    def test_f_sent_during_protect_check_returns_packet(self):
        sent = False

        def protect():
            nonlocal sent
            if not sent:
                self.peer.send(F_PACKET)
                sent = True
            return False

        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=protect,
            clock=SteppingClock(),
        )
        self.assert_packet(invocation)

    def test_f_sent_after_protect_exception_returns_packet(self):
        sent = False

        def protect():
            nonlocal sent
            try:
                raise ProtectionError("protected check")
            finally:
                if not sent:
                    self.peer.send(F_PACKET)
                    sent = True

        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=protect,
            clock=SteppingClock(),
        )
        self.assert_packet(invocation)

    def test_shared_guard_reports_caller_before_final(self):
        # The same assertion helper must distinguish different decision sites.
        helper = {"__name__": "pin_guard"}
        exec("def require():\n    raise ValueError('private diagnostic')", helper)
        for module, line in (("stock415", 4), ("coverage415", 6)):
            with self.subTest(module=module):
                scope = {"__name__": module, "require": helper["require"],
                         "publish": lambda: self.peer.send(F_PACKET)}
                exec("def check():\n    publish()\n" + "\n" * (line-3)
                     + "    require()\n", scope)
                invocation = self.invoke(limit_ns=FAR_LIMIT_NS, protect=scope["check"],
                                         clock=SteppingClock())
                self.assert_packet(invocation)
                self.assertEqual(invocation.codes, ["guard_exception_%s_%d" % (module, line)])

    def test_guard_diagnostic_failure_keeps_final(self):
        def protect():
            self.peer.send(F_PACKET)
            raise ProtectionError("private diagnostic")

        def broken_report(code):
            raise OSError("no trace writer")

        self.assertEqual(read_result(self.client, FAR_LIMIT_NS, protect,
                                     SteppingClock(), broken_report), F_PACKET)
        self.assert_no_retransmission()

    def test_no_f_by_deadline_reports_failure_without_resend(self):
        invocation = self.invoke(
            limit_ns=10_000,
            protect=lambda: True,
            clock=SteppingClock(start=0, step=10_000),
        )
        self.assert_failure(invocation)

    def test_eof_without_f_reports_failure_without_resend(self):
        self.peer.shutdown(socket.SHUT_WR)
        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=lambda: True,
            clock=SteppingClock(),
        )
        self.assert_failure(invocation)

    def test_refusal_without_f_reports_failure_without_resend(self):
        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=lambda: False,
            clock=SteppingClock(),
        )
        self.assert_failure(invocation)

    def test_exception_without_f_reports_failure_without_resend(self):
        def protect():
            raise ProtectionError("protected check")

        invocation = self.invoke(
            limit_ns=FAR_LIMIT_NS,
            protect=protect,
            clock=SteppingClock(),
        )
        self.assert_failure(invocation)


if __name__ == "__main__":
    unittest.main()
