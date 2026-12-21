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


class RawClose:
    def __init__(self, mode):
        self.mode = mode

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _size=-1):
        if self.mode == "open":
            raise TimeoutError
        if self.mode == "junk":
            return b"x"
        return b""


class ClosureWire:
    def __init__(self, content_length, raw_mode):
        body = payload()
        headers = (b"Content-Type: text/event-stream\r\nConnection: close\r\n")
        if content_length:
            headers += b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        self.data = b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n" + body
        self.content_length = content_length
        self.raw = RawClose(raw_mode)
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
        if buffering == 0:
            self.eof_requested = True
            return self.raw
        outer = self

        class Stream(io.BytesIO):
            def peek(stream, size):
                return stream.getvalue()[stream.tell():stream.tell() + size]

            def readinto(stream, target):
                if (not outer.content_length and outer.raw.mode == "open"
                        and stream.tell() == len(stream.getvalue())):
                    raise TimeoutError
                return super().readinto(target)

            def read(stream, *args):
                if (not outer.content_length and outer.raw.mode == "open"
                        and stream.tell() == len(stream.getvalue())):
                    raise TimeoutError
                return super().read(*args)

        return Stream(self.data)

    def shutdown(self, _how):
        self.interrupted.set()

    def close(self):
        self.closed = True


def run_once(content_length, raw_mode, wait_eof):
    wire = ClosureWire(content_length, raw_mode)
    with patch.object(bench.socket, "socket", return_value=wire), \
         patch.object(bench.socket, "getaddrinfo", side_effect=AssertionError("DNS")), \
         patch.object(bench, "time", SimpleNamespace(perf_counter_ns=lambda: wire.now)):
        result = bench.run_once(URL, "synthetic-model", wait_eof=wait_eof)
    return result, wire


class ClosureTests(unittest.TestCase):
    def test_content_length_body_end_is_not_socket_eof(self):
        unguarded, wire = run_once(True, "open", False)
        self.assertTrue(unguarded["ok"], unguarded)
        self.assertFalse(wire.eof_requested)
        guarded, wire = run_once(True, "open", True)
        self.assertEqual((guarded["ok"], guarded["error"]), (False, "timeout"))
        self.assertTrue(wire.eof_requested)
        closed, _ = run_once(True, "eof", True)
        self.assertTrue(closed["ok"], closed)

    def test_close_delimited_response_requires_eof_with_or_without_guard(self):
        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                result, _ = run_once(False, "open", guarded)
                self.assertEqual((result["ok"], result["error"]), (False, "timeout"))
        closed, _ = run_once(False, "eof", False)
        self.assertTrue(closed["ok"], closed)

    def test_sse_done_and_clean_trailer_are_independent(self):
        class Truncated(ClosureWire):
            def __init__(self):
                super().__init__(False, "eof")
                body = payload(done=False)
                self.data = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                             b"Connection: close\r\n\r\n" + body)

        wire = Truncated()
        with patch.object(bench.socket, "socket", return_value=wire), \
             patch.object(bench, "time", SimpleNamespace(perf_counter_ns=lambda: wire.now)):
            result = bench.run_once(URL, "synthetic-model", wait_eof=True)
        self.assertEqual((result["ok"], result["error"]), (False, "truncated"))
        junk, _ = run_once(True, "junk", True)
        self.assertEqual((junk["ok"], junk["error"]), (False, "bad_trailer"))

    def test_witness_needs_separate_eof_and_finish_not_run_once_ok(self):
        row, _ = run_once(True, "eof", True)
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
