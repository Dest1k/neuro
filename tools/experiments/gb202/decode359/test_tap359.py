# SPDX-License-Identifier: MIT
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage359
from tap359 import Capture, Emitter


class Tap(unittest.TestCase):
    def setUp(self):
        writer, self.reader = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(writer.close)
        self.addCleanup(self.reader.close)
        self.reader.settimeout(0.1)
        writer.settimeout(1.0)
        self.emit = Emitter(writer)
        self.log = []
        self.trace = Capture(lambda x, now: self.log.append((x.sent, x.groups[-1], now)),
                             lambda: self.log.append("zero"))

    def send(self, *args):
        self.emit(*args)
        self.trace.feed(self.reader.recv(100), 200)

    def test_terminal_and_no_replay(self):
        self.send(b"S", 10)
        self.send(b"T", 20, 1)
        self.send(b"Z", 50)
        self.send(b"T", 51, 10)
        self.trace.close()
        self.assertEqual(self.log, [(10, (20, 1), 200), "zero"])

    def test_drop_closes_even_if_next_group_looks_valid(self):
        self.send(b"S", 10)
        self.emit(b"T", 20, 1)
        self.reader.recv(100)
        self.send(b"T", 30, 7)
        self.assertEqual(self.log, ["zero"])

    def test_unknown_count(self):
        self.send(b"S", 10)
        self.send(b"T", 20)
        self.assertEqual(self.trace.reason, "progress")
        self.assertEqual(self.log, ["zero"])

    def test_future(self):
        self.send(b"S", 201)
        self.assertEqual(self.log, ["zero"])

    @unittest.skipUnless(os.getenv("NEURO_CLIENT_DIR"), "supply pinned synthetic client")
    def test_staged_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kit"
            stage359.prepare(Path(os.environ["NEURO_CLIENT_DIR"]), out)
            spec = importlib.util.spec_from_file_location("client359", out / "client.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Only the temporary fixture's expected response digest is synthetic.
            mod.CONTENT_SHA256 = hashlib.sha256(b" hello").hexdigest()
            def sse(delta, count, finish=None):
                choices = [] if delta is None else [dict(index=0, delta=delta, finish_reason=finish)]
                usage = dict(prompt_tokens=371, completion_tokens=count, total_tokens=371+count)
                row = dict(id="chatcmpl-fixture", choices=choices, usage=usage)
                return b"data: " + json.dumps(row).encode() + b"\n\n"
            def blocks():
                yield sse({"role": "assistant"}, 0)
                yield sse({"reasoning": "ignored"}, 1)
                yield sse({"content": " "}, 2)
                yield sse({"content": "hello"}, 7)
                self.trace.feed(self.reader.recv(100), 100)
                self.assertEqual(self.log, [(10, (23, 7), 100)])
                yield sse({}, 7, "length")
                self.trace.feed(self.reader.recv(100), 110)
                self.assertEqual(self.log[-1], "zero")
                yield sse(None, 7)
                yield b"data: [DONE]\n\n"
            self.send(b"S", 10)
            result = dict(chunk_ns=[])
            mod._stream(blocks(), iter(range(20, 50)).__next__, result, 7, "fixture", self.emit)
            self.assertTrue(result["digest_match"])
            self.assertEqual(result["content_first_ns"], 23)
            self.assertEqual(self.trace.reason, "finished")


if __name__ == "__main__":
    unittest.main()
