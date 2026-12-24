# SPDX-License-Identifier: MIT
"""In-memory transport only. No sockets, model, or synthetic process exit."""
from hashlib import sha256
import itertools
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client415 import Client


class Bridge(unittest.TestCase):
    def setUp(self):
        self.rid = "a" * 32
        self.payload = b'{"request_id":"' + self.rid.encode() + b'"}'
        self.entry = dict(rid=self.rid, body_sha256=sha256(self.payload).hexdigest())
        self.headers = b"X-Request-ID: " + self.rid.encode() + b"\r\n\r\n"
        self.now, self.marker, self.until = 10, 50, 90
        self.trace = []
        self.reply = b"HTTP/1.1 100 Continue\r\n\r\n"

    def client(self):
        return Client(self.entry, self.until, self.marker, clock=lambda: self.now)

    def hold(self, interim):
        self.trace.append(("hold", interim))
        return True

    def body(self, rid, held):
        self.trace.append(("body", rid, held))
        return True

    def exchange(self, handle, headers, payload, rid, tokens, until, callback,
                 *, marker_until_ns, clock):
        self.assertEqual((headers, payload, rid), (self.headers, self.payload, self.rid))
        self.assertEqual((tokens, until, marker_until_ns), (192, self.until, self.marker))
        self.trace.append("headers")
        self.callback = callback
        if self.reply != b"HTTP/1.1 100 Continue\r\n\r\n":
            raise ValueError("incomplete 100")
        self.now = 20
        self.assertIs(callback(clock()), True)
        self.trace.append("sent")
        self.now = 75
        return dict(rid=rid, body_sha256=sha256(payload).hexdigest(),
                    interim_ns=20, body_ns=25, finish_ns=70)

    def request(self, client=None, **replace):
        args = dict(exchange=self.exchange, handle=object(), headers=self.headers,
                    payload=self.payload, hold=self.hold, body=self.body)
        return (client or self.client()).run(**{**args, **replace})

    def test_order_and_marker_only_before_body(self):
        client = self.client()
        report = self.request(client)
        self.assertEqual(self.trace, ["headers", ("hold", 20), ("body", self.rid, True), "sent"])
        self.assertEqual(report["finish_ns"], 70)
        self.assertNotIn("code", report)
        with self.assertRaises(ValueError):
            self.request(client)
        with self.assertRaises(ValueError):
            self.callback(20)

    def test_before_send(self):
        with self.assertRaises(ValueError):
            self.request(payload=self.payload + b" ")
        with self.assertRaises(ValueError):
            self.request(headers=self.headers.replace(b"a"*32, b"b"*32))
        self.payload = self.payload.replace(b"a"*32, b"b"*32)
        self.entry["body_sha256"] = sha256(self.payload).hexdigest()
        with self.assertRaises(ValueError):
            self.request()
        self.assertFalse(self.trace)

    def test_no_interim_no_hold(self):
        self.reply = self.reply[:-1]
        with self.assertRaises(ValueError):
            self.request()
        self.assertEqual(self.trace, ["headers"])

    def test_hold_and_body_must_be_explicit(self):
        for kind in ("hold", "body"):
            self.now = 10
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.request(**{kind: lambda *args: 1})
        self.assertEqual(self.trace, ["headers", "headers", ("hold", 20)])

    def test_deadlines(self):
        for kind in ("hold", "body"):
            for field in ("marker", "until"):
                self.setUp()
                setattr(self, field, 30)
                def late(*args):
                    self.now = 30
                    return True
                with self.subTest(kind=kind, field=field), self.assertRaises(ValueError):
                    self.request(**{kind: late})
                self.assertNotIn("sent", self.trace)

    def test_unknown_does_not_repeat(self):
        def lost(*args, **kw):
            self.exchange(*args, **kw)
            raise TimeoutError
        client = self.client()
        with self.assertRaises(TimeoutError):
            self.request(client, exchange=lost)
        with self.assertRaises(ValueError):
            self.request(client)
        self.assertEqual(self.trace.count("sent"), 1)

    def test_duplicate_interim(self):
        def twice(*args, **kw):
            callback = args[6]
            self.now = 20
            self.assertIs(callback(20), True)
            callback(20)
        with self.assertRaises(ValueError):
            self.request(exchange=twice)
        self.assertEqual(self.trace, [("hold", 20), ("body", self.rid, True)])

    def test_missing_callback(self):
        with self.assertRaises(ValueError):
            self.request(exchange=lambda *args, **kw: {})


@unittest.skipUnless(os.getenv("NEURO_SERVICE_SOURCE"), "provide the private client source")
class Transport(unittest.TestCase):
    """Use the verified client parser on a memory stream. No service or launcher."""

    @classmethod
    def setUpClass(cls):
        source = (Path(os.environ["NEURO_SERVICE_SOURCE"]) / "client.py").read_bytes()
        if sha256(source).hexdigest() != "7011f4031159ccc8150ce6b69e4edc0d41c32f0fe8c224c2b97cc6edae4ab5d6":
            raise ValueError("unexpected client source")
        cls.transport = {}
        exec(compile(source, "client.py", "exec"), cls.transport)

    def setUp(self):
        self.events = []
        self.rid = "f"*32
        self.payload = json.dumps(dict(
            request_id=self.rid, max_tokens=192, stream=True,
            stream_options=dict(include_usage=True, continuous_usage_stats=True))).encode()
        self.headers = (b"POST /v1/chat/completions HTTP/1.1\r\nX-Neuro-Trial: live19\r\n"
                        b"X-Request-Id: " + self.rid.encode() + b"\r\nExpect: 100-continue\r\n"
                        b"Connection: close\r\nContent-Type: application/json\r\nContent-Length: "
                        + str(len(self.payload)).encode() + b"\r\n\r\n")
        self.request = Client(dict(rid=self.rid, body_sha256=sha256(self.payload).hexdigest()),
                              500, 300, clock=itertools.count(1).__next__)

    def check_transport(self, chunks, held, expected):
        events, payload = self.events, self.payload
        responses = iter(chunks)

        class Memory:
            def settimeout(self, _):
                pass

            def recv(self, _):
                return next(responses, b"")

            def sendall(self, data):
                events.append("payload" if data == payload else "headers")

            def close(self):
                events.append("close")

        def hold(stamp):
            events.append("hold")
            return held

        def body(rid, ok):
            self.assertEqual((rid, ok), (self.rid, True))
            events.append("body")
            return True

        # No model response is supplied. Even an approved body must not succeed.
        args = (self.transport["exchange"], Memory(), self.headers, self.payload, hold, body)
        with self.assertRaises(self.transport["ExchangeError"]):
            self.request.run(*args)
        with self.assertRaises(ValueError):
            self.request.run(*args)
        self.assertEqual(events, expected)

    def test_fragmented_continue_then_lost_reply(self):
        self.check_transport([b"HTTP/1.1 100 Cont", b"inue\r\n\r\n"], True,
                             ["headers", "hold", "body", "payload", "close"])

    def test_partial_continue(self):
        self.check_transport([b"HTTP/1.1 100 Continue\r\n"], True, ["headers", "close"])

    def test_hold_refused(self):
        self.check_transport([self.transport["INTERIM"]], False, ["headers", "hold", "close"])


if __name__ == "__main__":
    unittest.main()
