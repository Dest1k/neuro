"""EOF67 closure ordering with in-memory HTTP streams only."""
import io
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "tools"),
    str(ROOT / "tools/experiments/gb202/isolate64"),
    str(ROOT / "tools/experiments/gb202/live19"),
]
import bench_vllm_residual as bench
import control_witness

URL = "http://127.0.0.1:8000/v1"
DONE = b"data: [DONE]\n\n"


def event(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


def payload(*, done=True):
    body = event(dict(choices=[dict(index=0, delta=dict(content="x"))]))
    body += event(dict(choices=[], usage=dict(prompt_tokens=5, completion_tokens=1)))
    return body + (DONE if done else b"")


class ClosureWire:
    def __init__(self, framing, mode, *, done=True):
        body = payload(done=done)
        headers = b"Content-Type: text/event-stream\r\nConnection: close\r\n"
        if framing == "length":
            headers += b"Content-Length: %d\r\n" % len(body)
        elif framing == "chunked":
            headers += b"Transfer-Encoding: chunked\r\n"
            body = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        data = b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n" + body
        self.source = io.BytesIO(data + (b"x" if mode == "prefetched" else b""))
        self.mode = mode
        self.readers = []
        self.sent = bytearray()
        self.now = 12_345_678
        self.closed = False
        self.eof_requested = False
        self.interrupted = threading.Event()

    def connect(self, _address):
        pass

    def sendall(self, data):
        self.sent.extend(data)

    def settimeout(self, _seconds):
        pass

    def makefile(self, _mode, buffering=None):
        # Every view consumes the same bytes. An HTTP buffer can read past
        # the end of a framed response before a second reader is consulted.
        class Source(io.RawIOBase):
            def readable(raw):
                return True

            def readinto(raw, target):
                n = self.source.readinto(target)
                if n:
                    return n
                self.eof_requested = True
                if self.mode == "open":
                    raise TimeoutError
                if self.mode == "later":
                    self.mode = "eof"
                    target[0] = ord("x")
                    return 1
                return 0

        reader = Source() if buffering == 0 else io.BufferedReader(Source())
        self.readers.append(reader)
        return reader

    def shutdown(self, _how):
        self.interrupted.set()

    def close(self):
        self.closed = True


def run_once(framing, mode, wait_eof, *, done=True):
    wire = ClosureWire(framing, mode, done=done)
    with patch.object(bench.socket, "socket", return_value=wire), \
         patch.object(bench.socket, "getaddrinfo", side_effect=AssertionError("DNS")), \
         patch.object(bench, "time", SimpleNamespace(perf_counter_ns=lambda: wire.now)):
        result = bench.run_once(URL, "synthetic-model", wait_eof=wait_eof)
    return result, wire


class ClosureTests(unittest.TestCase):
    def test_body_end_is_not_socket_eof(self):
        for framing in ("length", "chunked"):
            with self.subTest(framing=framing):
                unguarded, wire = run_once(framing, "open", False)
                self.assertTrue(unguarded["ok"], unguarded)
                self.assertFalse(wire.eof_requested)
                guarded, wire = run_once(framing, "open", True)
                self.assertEqual((guarded["ok"], guarded["error"]), (False, "timeout"))
                self.assertTrue(wire.eof_requested)
                self.assertTrue(all(reader.closed for reader in wire.readers))
                closed, _ = run_once(framing, "eof", True)
                self.assertTrue(closed["ok"], closed)

    def test_extra_byte_rejected_before_or_after_http_read_ahead(self):
        for framing in ("length", "chunked"):
            for mode in ("prefetched", "later"):
                with self.subTest(framing=framing, mode=mode):
                    row, wire = run_once(framing, mode, True)
                    self.assertEqual((row["ok"], row["error"]), (False, "bad_trailer"))
                    self.assertEqual(len(wire.readers), 1)
                    self.assertTrue(wire.readers[0].closed)

    def test_close_delimited_response_requires_eof_with_or_without_guard(self):
        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                result, _ = run_once("close", "open", guarded)
                self.assertEqual((result["ok"], result["error"]), (False, "timeout"))
        closed, _ = run_once("close", "eof", False)
        self.assertTrue(closed["ok"], closed)

    def test_eof_without_sse_done_is_truncated(self):
        result, _ = run_once("close", "eof", True, done=False)
        self.assertEqual((result["ok"], result["error"]), (False, "truncated"))

    def test_witness_needs_separate_eof_and_finish_not_run_once_ok(self):
        row, _ = run_once("length", "eof", True)
        self.assertTrue(row["ok"] and "eof_ns" not in row and "finish_ns" not in row)
        proof = dict(
            ok=True,
            digest_match=True,
            error_free=True,
            http_status=200,
            prompt_tokens=371,
            completion_tokens=64,
            body_ns=row["start_ns"] - 2,
            headers_ns=row["start_ns"] - 1,
            content_first_ns=row["content_first_ns"],
            done_ns=row["done_ns"] + 1,
        )
        with self.assertRaises(ValueError):
            control_witness.delivered(proof)
        with self.assertRaises(ValueError):
            control_witness.delivered(dict(proof, eof_ns=proof["done_ns"], finish_ns=proof["done_ns"] + 1))
        control_witness.delivered(dict(proof, eof_ns=proof["done_ns"] + 1, finish_ns=proof["done_ns"] + 2))


if __name__ == "__main__":
    unittest.main()
