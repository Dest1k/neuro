"""Synthetic HTTP streams only. No listener, resolver, credentials or GPU."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_vllm_residual as bench


URL = "http://127.0.0.1:8000/v1"
KEY = "synthetic-bearer-only"
TEXT = "not-for-output"
DONE = b"data: [DONE]\n\n"
RID = "1a" * 16
ECHO = b"x-request-id: " + RID.encode() + b"\r\n"


def event(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


FINISH = event(dict(choices=[dict(index=0, finish_reason="length", delta={})]))


def delta(**fields):
    return event(dict(choices=[dict(index=0, delta=fields)]))


def usage(tokens):
    return event(dict(choices=[], usage=dict(prompt_tokens=23, completion_tokens=tokens)))


def traced_frames():
    return [dict(id="chatcmpl-" + RID, **payload) for payload in (
        dict(choices=[dict(delta=dict(role="assistant"))]),
        dict(choices=[dict(delta=dict(reasoning=TEXT))]),
        dict(choices=[dict(delta=dict(content=TEXT))]),
        dict(choices=[dict(delta={}, finish_reason="length")]),
        dict(choices=[], usage=dict(completion_tokens=5)))]


def response(body, status=b"200 OK", headers=b""):
    return (b"HTTP/1.1 " + status + b"\r\nContent-Type: text/event-stream; charset=utf-8\r\n"
            b"Connection: close\r\n" + headers + b"\r\n" + body)


class Wire:
    def __init__(self):
        self.payload = response(delta(content=TEXT) + usage(1) + DONE)
        self.sent = bytearray()
        self.start = self.now = 12_345_678
        self.closed = False
        self.eof_requested = False
        self.interrupted = threading.Event()

    def connect(self, address):
        self.address = address

    def sendall(self, data):
        self.sent.extend(data)

    def settimeout(self, seconds):
        self.timeout = seconds

    def makefile(self, mode):
        class Stream(io.BytesIO):
            headers = True

            def peek(stream, size):
                return stream.getvalue()[stream.tell():stream.tell() + size]

            def read(stream, size=-1):
                data = super().read(size)
                if size == 1 and not data:
                    self.eof_requested = True
                return data

            def readline(stream, *args):
                if self.payload is None:
                    if not self.interrupted.wait(1):
                        raise AssertionError("slow peer was not interrupted")
                    raise TimeoutError
                line = super().readline(*args)
                if line in (b"\n", b"\r\n"):
                    if stream.headers:
                        stream.headers = False
                    else:
                        self.now += 10_000_000  # 10ms per SSE event, including metadata
                return line

        return Stream(self.payload or b"")

    def shutdown(self, how):
        self.interrupted.set()

    def close(self):
        self.closed = True


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.wire = Wire()
        self.open = self.enterContext(patch.object(bench.socket, "socket", return_value=self.wire))
        self.enterContext(patch.object(bench.socket, "getaddrinfo", side_effect=AssertionError("DNS")))
        self.tls = self.enterContext(patch.object(bench.ssl, "create_default_context"))
        self.tls.return_value.wrap_socket.return_value = self.wire
        self.enterContext(patch.object(bench, "time", SimpleNamespace(perf_counter_ns=lambda: self.wire.now)))

    def test_first_signal_ignores_empty_chunks_and_fires_once(self):
        for name in ("reasoning", "reasoning_content", "content"):
            signal = threading.Event()
            seen = []
            self.wire.payload = response(delta(role="assistant", content="") +
                                         delta(**{name: " \n"}) +
                                         delta(**{name: TEXT}) + delta(content=TEXT) + usage(3) + DONE)
            with patch.object(signal, "set", side_effect=lambda: seen.append(self.wire.now)):
                result = bench.run_once(URL, "m", first_token_event=signal)
            self.assertTrue(result["ok"])
            self.assertEqual(seen, [result["first_ns"]])
            self.assertEqual(result["chunk_ns"], [result["first_ns"], result["last_ns"]])
        signal.set()
        self.assertEqual(bench.run_once(URL, "m", first_token_event=signal)["error"], "invalid_config")

    def test_reasoning_content_counts_and_distinct_token_estimate(self):
        self.wire.payload = response(
            b": heartbeat\r\n\r\n" + delta(role="assistant", content="") +
            delta(reasoning=TEXT) + delta(reasoning_content=TEXT) + delta(content=None) +
            delta(content=TEXT) + event(dict(choices=[dict(delta={}, finish_reason="length")])) +
            usage(7) + DONE)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = bench.run_once(URL, "synthetic-model", api_key=KEY)
        self.assertEqual(out.getvalue(), "")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["finish_reason"], "length")
        self.assertEqual([result[k + "_ns"] - self.wire.start for k in ("start", "first", "last", "done")],
                         [0, 30_000_000, 60_000_000, 90_000_000])
        self.assertEqual(result["reasoning_first_ns"], result["first_ns"])
        self.assertEqual(result["content_first_ns"], result["last_ns"])
        self.assertEqual(result["chunks"], 3)
        self.assertEqual(result["reasoning_chunks"], 2)
        self.assertEqual(result["content_chunks"], 1)
        self.assertEqual(result["prompt_tokens"], 23)
        self.assertEqual(result["completion_tokens"], 7)
        self.assertEqual(result["ttft_ms"], 30)
        self.assertEqual(result["chunk_gap_ms"]["n"], 2)
        self.assertEqual(result["chunk_gap_ms"]["p50"], 15)
        self.assertAlmostEqual(result["chunk_gap_ms"]["p95"], 19.5)
        self.assertAlmostEqual(result["chunk_gap_ms"]["p99"], 19.9)
        self.assertEqual(result["itl_est_ms"], 5)
        self.assertEqual(result["decode_tok_s"], 200)
        self.assertAlmostEqual(result["total_tok_s"], 7 / .09)
        for private in (KEY, TEXT, "synthetic-model", URL):
            self.assertNotIn(private, json.dumps(result))
        self.assertEqual(self.wire.address, ("127.0.0.1", 8000))
        self.assertTrue(self.wire.closed)
        headers, body = bytes(self.wire.sent).split(b"\r\n\r\n")
        self.assertTrue(headers.startswith(b"POST /v1/chat/completions HTTP/1.1"))
        self.assertIn(b"Authorization: Bearer " + KEY.encode(), headers)
        payload = json.loads(body)
        self.assertTrue(payload["stream"])
        self.assertTrue(payload["stream_options"]["include_usage"])
        self.assertEqual(payload["max_tokens"], 64)
        self.assertEqual(len(payload["messages"]), 1)
        self.assertEqual(payload["messages"][0]["role"], "user")
        self.assertNotIn(KEY.encode(), body)

    def test_post_timestamps_exclude_connection_and_response(self):
        ms = 1_000_000
        start = self.wire.start
        makefile = self.wire.makefile

        def connect(address):
            self.wire.now += 2 * ms

        def send(data):
            # The library may split the POST across multiple writes.
            self.wire.now = start + 5 * ms

        def receive(*args, **kwargs):
            self.wire.now += 7 * ms
            return makefile(*args, **kwargs)

        with patch.object(self.wire, "connect", connect), patch.object(self.wire, "sendall", send), \
                patch.object(self.wire, "makefile", receive):
            result = bench.run_once(URL, "m")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["start_ns"], start)
        self.assertEqual(result["post_begin_ns"], start + 2 * ms)
        self.assertEqual(result["post_return_ns"], start + 5 * ms)
        self.assertEqual(result["first_ns"], start + 22 * ms)
        self.assertEqual(result["ttft_ms"], 22)

    def test_post_timestamps_on_transport_failure(self):
        for stage in ("connect", "sendall"):
            with self.subTest(stage=stage), patch.object(self.wire, stage, side_effect=OSError):
                result = bench.run_once(URL, "m")
                self.assertEqual(result["error"], "transport")
                self.assertEqual(result["post_begin_ns"], self.wire.start if stage == "sendall" else None)
                self.assertIsNone(result["post_return_ns"])
                self.assertIsNone(result["first_ns"])

    def test_explicit_proxy_close(self):
        self.assertTrue(bench.run_once(URL, "m", wait_eof=True)["ok"])
        self.assertTrue(self.wire.eof_requested)
        self.wire.payload += b"unexpected"
        self.assertEqual(bench.run_once(URL, "m", wait_eof=True)["error"], "bad_trailer")

    def test_request_id_is_opt_in_and_does_not_change_the_prompt(self):
        body = delta(content=TEXT) + FINISH + usage(5) + DONE
        self.wire.payload = response(body, headers=ECHO)
        ordinary = bench.run_once(URL, "m")
        self.assertTrue(ordinary["ok"])
        self.assertNotIn("request_id", ordinary)
        self.assertNotIn(b"x-request-id", bytes(self.wire.sent).lower())
        original = bytes(self.wire.sent).split(b"\r\n\r\n", 1)[1]
        self.wire.sent.clear()
        traced = bench.run_once(URL, "m", request_id=RID)
        self.assertTrue(traced["ok"] and traced["request_id_confirmed"] and self.wire.eof_requested)
        self.assertEqual(traced["request_id"], RID)
        self.assertNotIn("server_itl_ms", traced)
        headers, payload = bytes(self.wire.sent).split(b"\r\n\r\n", 1)
        self.assertIn(b"x-request-id: " + RID.encode(), headers.lower())
        self.assertEqual(payload, original)

    def test_missing_duplicate_or_foreign_echo_is_rejected_before_first_payload(self):
        body = delta(content=TEXT) + FINISH + usage(2) + DONE
        for headers in (b"", ECHO * 2, b"X-Request-Id: untrusted-value\r\n"):
            signal = threading.Event()
            self.wire.payload = response(body, headers=headers)
            row = bench.run_once(URL, "m", request_id=RID, first_token_event=signal)
            self.assertEqual(row["error"], "request_id_mismatch")
            self.assertFalse(row["ok"] or row["request_id_confirmed"] or signal.is_set())
            self.assertNotIn("untrusted-value", json.dumps(row))

    def test_explicit_json_sse_echo_through_gateway_without_response_header(self):
        body = b"".join(map(event, traced_frames())) + DONE
        self.wire.payload = response(body)
        out = io.StringIO()
        with redirect_stdout(out):
            code = bench.main(["--url", URL, "--model", "m", "--request-id", RID,
                               "--request-id-mode", "json_sse"])
        self.assertEqual(code, 0)
        self.open.assert_called_once()
        row = json.loads(out.getvalue())
        self.assertTrue(row["ok"] and row["request_id_confirmed"] and self.wire.eof_requested)
        self.assertEqual(row["request_id_mode"], "json_sse")
        self.assertEqual(row["ttft_ms"], 20)
        self.assertEqual(row["chunks"], 2)
        self.assertEqual(row["completion_tokens"], 5)
        self.assertNotIn("server_itl_ms", row)
        self.assertNotIn(TEXT, out.getvalue())
        headers, payload = bytes(self.wire.sent).split(b"\r\n\r\n", 1)
        self.assertIn(b"x-request-id: " + RID.encode(), headers.lower())
        self.assertEqual(json.loads(payload), dict(json.loads(bench._request("m", 64, 0)), request_id=RID))

    def test_json_sse_conflicts_including_late_frames_never_confirm(self):
        for i in range(len(traced_frames())):
            for value in (None, "chatcmpl-foreign", RID):
                frames = traced_frames()
                if value is None:
                    del frames[i]["id"]
                else:
                    frames[i]["id"] = value
                self.wire.payload = response(b"".join(map(event, frames)) + DONE, headers=ECHO)
                signal = threading.Event()
                row = bench.run_once(URL, "m", request_id=RID, request_id_mode="json_sse",
                                     first_token_event=signal)
                self.assertEqual(row["error"], "response_id_mismatch")
                self.assertFalse(row["ok"] or row["request_id_confirmed"])
                self.assertEqual(signal.is_set(), i > 1)
                self.assertNotIn("foreign", json.dumps(row))
        self.assertEqual(self.open.call_count, 3 * len(traced_frames()))

    def test_json_sse_has_no_fallback_and_rejects_bad_headers_or_invalid_config(self):
        for mode, key in (("auto", RID), ("json_sse", None), ("json_sse", "0" * 32)):
            row = bench.run_once(URL, "m", request_id=key, request_id_mode=mode)
            self.assertEqual(row["error"], "invalid_config")
        self.open.assert_not_called()
        body = b"".join(map(event, traced_frames())) + DONE
        for mode, headers in (("header", b""), ("json_sse", ECHO * 2),
                              ("json_sse", b"X-Request-Id: foreign\r\n")):
            self.wire.payload = response(body, headers=headers)
            row = bench.run_once(URL, "m", request_id=RID, request_id_mode=mode)
            self.assertEqual(row["error"], "request_id_mismatch")
            self.assertFalse(row["ok"] or row["request_id_confirmed"])
            self.assertIsNone(row["first_ns"])
        self.assertEqual(self.open.call_count, 3)

    def test_correlated_attempt_requires_one_terminal_choice_and_complete_transfer(self):
        chunk = delta(content=TEXT)
        for body, error in ((chunk + usage(2), "missing_finish"),
                            (chunk + b'data: {"error":1,"error":null}\n\n', "bad_stream"),
                            (event(dict(choices=[dict(index=False)])), "bad_stream"),
                            (event(dict(choices=[None])), "bad_stream"),
                            (chunk + FINISH + FINISH + usage(2), "choice_after_finish"),
                            (chunk + FINISH + chunk + usage(2), "choice_after_finish"),
                            (chunk + usage(2) + FINISH, "choice_after_usage"),
                            (chunk + FINISH + usage(2) + usage(3), "duplicate_usage")):
            self.wire.payload = response(body + DONE, headers=ECHO)
            row = bench.run_once(URL, "m", request_id=RID)
            self.assertEqual(row["error"], error)
            self.assertFalse(row["request_id_confirmed"])
        body = chunk + FINISH + usage(2) + DONE
        self.wire.payload = response(body, headers=ECHO + b"Content-Length: %d\r\n" % len(body)) + b"x"
        row = bench.run_once(URL, "m", request_id=RID)
        self.assertEqual(row["error"], "bad_trailer")
        self.assertFalse(row["ok"] or row["request_id_confirmed"])

    def test_invalid_request_id_never_sent_or_recorded(self):
        for value in (False, 1, "1" * 31, "0" * 32, RID.upper(), RID + "\n", "2" * 32):
            row = bench.run_once(URL, "m", api_key="2" * 32, request_id=value)
            self.assertEqual(row["error"], "invalid_config")
            self.assertNotIn("request_id", row)
        self.open.assert_not_called()

    def test_done_does_not_hide_unfinished_http_body(self):
        msg = delta(content=TEXT) + usage(1) + DONE
        self.wire.payload = response(msg + b"oops")
        self.assertEqual(bench.run_once(URL, "m")["error"], "bad_trailer")
        chunk = (b"%x\r\n" % len(msg)) + msg + b"\r\n"
        self.wire.payload = response(chunk, headers=b"Transfer-Encoding: chunked\r\n")
        self.assertFalse(bench.run_once(URL, "m")["ok"])

    def test_chunked_single_fragment_cannot_yield_itl(self):
        body = delta(content=TEXT, reasoning=TEXT) + usage(10) + DONE
        wire = b"".join(b"%x\r\n" % len(part) + part + b"\r\n" for part in (body[:8], body[8:]))
        self.wire.payload = response(wire + b"0\r\n\r\n", headers=b"Transfer-Encoding: chunked\r\n")
        result = bench.run_once("http://[::1]:8000/v1/chat/completions", "m")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.wire.address, ("::1", 8000))
        self.assertEqual(result["chunks"], 1)
        for key in ("chunk_gap_ms", "decode_tok_s", "itl_est_ms"):
            self.assertIsNone(result[key])

    def test_lan_restrictions_and_tls(self):
        for url in ("http://remote.invalid/v1", "http://127.0.0.1?secret", "http://localhost:0",
                    "http://user:pass@127.0.0.1/v1", "http://[::1]other", "http://127.0.0.1/../v1",
                    "http://127.0.0.1/v1#bad", "http://127.0.0.1/\r\n", "http://169.254.169.254",
                    "http://8.8.8.8/v1", "http://[::ffff:127.0.0.1]"):
            with self.subTest(url=url):
                self.assertEqual(bench.run_once(url, "m", allow_remote=True)["error"], "invalid_config")
        for kwargs in (dict(api_key="bad\r\nheader"), dict(api_key=""), dict(max_tokens=0),
                       dict(max_tokens=2049), dict(timeout=float("nan")), dict(timeout=121),
                       dict(prompt_id=True)):
            self.assertEqual(bench.run_once(URL, "m", **kwargs)["error"], "invalid_config")
        host = "192.168.10.10"
        self.assertFalse(bench.run_once("http://" + host, "m")["ok"])
        self.assertFalse(bench.run_once("http://" + host, "m", api_key=KEY, allow_remote=True)["ok"])
        self.open.assert_not_called()
        result = bench.run_once("https://" + host + "/v1", "m", api_key=KEY, allow_remote=True)
        self.assertTrue(result["ok"])
        self.tls.return_value.wrap_socket.assert_called_once_with(self.wire, server_hostname=host)
        self.assertEqual(self.wire.address, (host, 443))

    def test_partial_or_malformed_stream_never_reports_throughput(self):
        chunk = delta(content=TEXT)
        for body, error in (
                (chunk + usage(1), "truncated"),
                (chunk + DONE, "missing_usage"),
                (usage(1) + DONE, "no_output"),
                (chunk + usage(True) + DONE, "bad_usage"),
                (chunk + usage(10000) + DONE, "bad_usage"),
                (event({"error": {"message": TEXT}}) + DONE, "api_error"),
                (b"event: error\ndata: " + TEXT.encode() + b"\n\n", "api_error"),
                (b"data: invalid\n\n", "bad_stream"),
                (b"data: " + b"a" * bench.MAX_EVENT, "too_large")):
            with self.subTest(error=error):
                self.wire.payload = response(body)
                result = bench.run_once(URL, "m", api_key=KEY)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], error)
                self.assertIsNone(result["decode_tok_s"])
                self.assertIsNone(result["total_tok_s"])
                self.assertNotIn(TEXT, json.dumps(result))
                self.assertNotIn(KEY, json.dumps(result))

    def test_no_redirect_or_retry_and_bounded_body(self):
        for status, headers in ((b"302 Found", b"Location: http://other.invalid\r\n"),
                                (b"503 Busy", b""), (b"200 OK", b"Content-Encoding: gzip\r\n"),
                                (b"200 OK", b"Content-Length: 10000000\r\n")):
            self.open.reset_mock()
            self.wire.payload = response(TEXT.encode(), status, headers)
            result = bench.run_once(URL, "m", api_key=KEY)
            self.assertFalse(result["ok"])
            self.assertEqual(result["http_status"], int(status[:3]))
            self.assertEqual(result["post_begin_ns"], self.wire.start)
            self.assertEqual(result["post_return_ns"], self.wire.start)
            self.assertNotIn(TEXT, json.dumps(result))
            self.open.assert_called_once()

    def test_deadline_interrupts_slow_peer(self):
        self.wire.payload = None
        result = bench.run_once(URL, "m", timeout=.03)
        self.assertEqual(result["error"], "timeout")
        self.assertEqual(result["post_begin_ns"], self.wire.start)
        self.assertEqual(result["post_return_ns"], self.wire.start)
        self.assertTrue(self.wire.interrupted.is_set())
        self.assertTrue(self.wire.closed)

    def test_cli_one_request_only_no_key_or_text_echo(self):
        args = ["--url", URL, "--model", "m", "--key-env", "TEST_TOKEN"]
        env = SimpleNamespace(environ={"TEST_TOKEN": KEY, "HTTP_PROXY": "http://proxy.invalid"})
        out = io.StringIO()
        with patch.object(bench, "os", env), redirect_stdout(out):
            self.assertEqual(bench.main(args), 0)
        self.open.assert_called_once()
        self.assertIn(KEY.encode(), self.wire.sent)
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn(TEXT, out.getvalue())
        self.assertTrue(json.loads(out.getvalue())["ok"])
        with redirect_stderr(out), self.assertRaises(SystemExit):
            bench.main(args + ["--api-key", KEY])
        self.assertNotIn(KEY, out.getvalue())
        self.open.assert_called_once()


class OverlapTests(unittest.TestCase):
    window = dict(ok=True, first_ns=100_000_000, last_ns=350_000_000)

    def test_inclusive_inner_samples_only_and_independent_spans(self):
        samples = [(99_999_999, 0, 99999, 0), (100_000_000, 0, 10, 500),
                   (150_000_000, 3, 80, -1), (150_000_000, 0, 1010, 0),
                   (300_000_000, 0, 1010, 0), (350_000_000, 3, 80, -2),
                   (350_000_001, 3, 99999, 500), (200_000_000, 1, 200, 500)]
        result = bench.summarize_overlap(self.window, samples, [0, 3])
        self.assertTrue(result["ok"])
        self.assertEqual(result["active_devices"], 1)
        busy, stopped = result["per_device"]["0"], result["per_device"]["3"]
        self.assertEqual((busy["delta_tiles"], busy["elapsed_ns"]), (1000, 200_000_000))
        self.assertAlmostEqual(result["th_s"], 1000 * 524288 / .2 / 1e12)
        self.assertEqual((busy["coverage"], busy["active_fraction"], busy["zero_fraction"]), (.8, .25, .75))
        self.assertEqual(busy["duty_zero_fraction"], 2 / 3)
        self.assertEqual(stopped["max_gap_ns"], 200_000_000)
        self.assertEqual((stopped["th_s"], stopped["zero_fraction"]), (0, 1))
        self.assertEqual((stopped["duty_lost_fraction"], stopped["duty_ungated_fraction"]), (.5, .5))
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_no_fabricated_zero_for_missing_samples_corruption_or_stale(self):
        valid = [(100_000_000, 1, 10, 20), (200_000_000, 1, 11, 0)]
        for rows, reason in (
                ([], "insufficient_samples"), ([(100, 1)], "insufficient_samples"),
                ([(100, 1), (100, 2)], "nonmonotonic_clock"),
                ([(200, 1), (150, 2)], "nonmonotonic_clock"),
                ([(100, 9), (200, 0), (250, 12)], "counter_reset"),
                ([(100, -1), (200, 0)], "invalid_sample"),
                ([(100, 0), (301, 1)], "stale"), ([(301, 0), (350, 1)], "stale"),
                ([(100, 0), (149, 1)], "stale")):
            with self.subTest(rows=rows):
                samples = valid + [(t * 10**6, 0, n, 0) for t, n in rows]
                result = bench.summarize_overlap(self.window, samples, [0, 1])
                self.assertFalse(result["ok"])
                self.assertIsNone(result["th_s"])
                self.assertEqual(result["stale"], reason == "stale")
                self.assertEqual(result["per_device"]["0"]["error"], reason)
                self.assertIsNone(result["per_device"]["0"]["th_s"])
                self.assertGreater(result["per_device"]["1"]["th_s"], 0)

    def test_invalid_request_and_device_set(self):
        for timing in ({}, dict(first_ns=1, last_ns=1), dict(first_ns=2, last_ns=1),
                       dict(self.window, ok=False)):
            self.assertFalse(bench.summarize_overlap(timing, [], [0])["ok"])
        for devices in ([], [0, 0], [-1], [True]):
            with self.assertRaises(ValueError):
                bench.summarize_overlap(self.window, [], devices)


if __name__ == "__main__":
    unittest.main()
