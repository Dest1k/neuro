# SPDX-License-Identifier: MIT
"""Replay a synthetic paired client exchange entirely in memory."""
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parent))
import client251

ROOT = os.environ.get("CLEAR247_SCALE")
RID = "2" * 32


def encode(obj):
    return json.dumps(obj, sort_keys=True).encode()


def response():
    def frame(n, content=None, reason=None):
        choices = [] if content is None else [
            dict(index=0, delta=dict(content=content), finish_reason=reason)]
        usage = dict(prompt_tokens=371, completion_tokens=n, total_tokens=371+n)
        obj = dict(id="chatcmpl-" + RID, choices=choices, usage=usage)
        return b"data: " + encode(obj) + b"\r\n\r\n"

    data = (frame(0, "") + frame(6, "a") + frame(192, "b", "length")
            + frame(192) + b"data: [DONE]\r\n\r\n")
    head = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"X-Request-ID: " + RID.encode() + b"\r\nContent-Length: "
            + str(len(data)).encode() + b"\r\n\r\n")
    # Split the first SSE field so the parser must retain prefetched bytes.
    return head + data[:3], data[3:]


@unittest.skipUnless(ROOT, "requires authenticated client archive")
class Exchange(unittest.TestCase):
    def setUp(self):
        raw = (Path(ROOT) / "b48/release/client.py").read_bytes()
        client = self.client = {}
        exec(compile(client251.adapt(raw), "<local-client>", "exec"), client)
        payload = dict(max_tokens=192)
        client["INPUT_SHA256"] = sha256(encode(payload)).hexdigest()
        client["CONTENT_SHA256"] = sha256(b"ab").hexdigest()
        prepared = client["prepare_body"](payload, encode)
        self.body = client["bind_body"](prepared, RID)
        self.sock = Mock(spec=["sendall", "settimeout", "recv", "close", "permission"])

    def exchange(self, *, permit=True, eof=b""):
        self.head = (b"POST /v1/chat/completions HTTP/1.1\r\nX-Neuro-Trial: live19\r\n"
                     b"X-Request-ID: " + RID.encode() + b"\r\nExpect: 100-continue\r\n"
                     b"Connection: close\r\nContent-Type: application/json\r\n"
                     b"Content-Length: " + str(len(self.body)).encode() + b"\r\n\r\n")
        self.sock.recv.side_effect = [b"HTTP/1.1 100 Continue\r\n\r\n", *response(), eof]
        self.sock.permission.return_value = permit
        return self.client["exchange"](self.sock, self.head, self.body, RID, 192, 10000,
                                       self.sock.permission, marker_until_ns=1000,
                                       clock=count(1).__next__)

    def check_calls(self, result, sent):
        recv = call.recv(self.client["MAX_EVENT"])
        expected = [call.sendall(self.head), recv, call.permission(result["interim_ns"])]
        if sent:
            expected.extend([call.sendall(self.body), recv, recv, recv])
        self.assertEqual([c for c in self.sock.mock_calls if c[0] != "settimeout"],
                         expected + [call.close()])

    def test_body_after_permission_and_success_after_eof(self):
        row = self.exchange()
        self.check_calls(row, True)
        for key in ("ok", "error_free", "assignment_match", "answer_correct"):
            self.assertIs(row[key], True)
        self.assertEqual(row["rid"], RID)
        self.assertEqual(row["body_sha256"], sha256(self.body).hexdigest())
        self.assertEqual([n for _, n in row["usage_samples"]], [0, 6, 192])
        self.assertEqual([t for t, _ in row["usage_samples"][1:]], row["chunk_ns"])
        times = [row[k+"_ns"] for k in ("interim", "body", "headers", "content_first",
                                         "finish_reason", "usage", "done", "body_end",
                                         "eof", "finish")]
        self.assertTrue(all(a < b for a, b in zip(times, times[1:])))

    def test_hold_refused_no_body(self):
        with self.assertRaisesRegex(self.client["ExchangeError"], "^hold$") as exc:
            self.exchange(permit=False)
        row = exc.exception.result
        self.check_calls(row, False)
        self.assertFalse(row["ok"])
        self.assertNotIn("body_ns", row)

    def test_done_without_eof_no_resend_or_progress_credit(self):
        with self.assertRaisesRegex(self.client["ExchangeError"], "^timeout$") as exc:
            self.exchange(eof=TimeoutError())
        row = exc.exception.result
        self.check_calls(row, True)
        self.assertLess(row["done_ns"], row["body_end_ns"])
        self.assertFalse(row["ok"])
        for key in ("eof_ns", "usage_samples", "assignment_match", "answer_correct"):
            self.assertNotIn(key, row)

    def test_profile_changed_after_binding_no_headers(self):
        obj = json.loads(self.body)
        obj["stream_options"]["continuous_usage_stats"] = False
        self.body = encode(obj)
        with self.assertRaisesRegex(self.client["ExchangeError"], "^request_profile$"):
            self.exchange()
        self.assertEqual(self.sock.mock_calls, [call.close()])


if __name__ == "__main__":
    unittest.main()
