"""Synthetic Prometheus documents and in-memory HTTP wire fixtures only."""
import io
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vllm_signals import Collector, Snapshot, read_metrics


def engine(labels="", *, running=0, waiting=0, prompt=0, generation=0, kv=None,
           ttft=None, itl=None, old=False):
    data = {"num_requests_running": running, "num_requests_waiting": waiting,
            "prompt_tokens_total": prompt, "generation_tokens_total": generation}
    if kv is not None:
        data["gpu_cache_usage_perc" if old else "kv_cache_usage_perc"] = kv
    if ttft:
        data["time_to_first_token_seconds_sum"], data["time_to_first_token_seconds_count"] = ttft
    if itl:
        name = "time_per_output_token_seconds" if old else "inter_token_latency_seconds"
        data[name + "_sum"], data[name + "_count"] = itl
    return "".join(f"vllm:{key}{labels} {v}\n" for key, v in data.items())


class SignalTests(unittest.TestCase):
    def test_idle_without_optional_signals_and_first_sample(self):
        collector = Collector()
        text = engine(prompt=300, generation=20)
        expected = Snapshot(0, 0, None, None, None, False, False)
        self.assertEqual(collector.observe(text), expected)
        self.assertEqual(collector.observe(text), expected)
        prefill = collector.observe(engine(running=1, prompt=301, generation=20))
        self.assertEqual(prefill, Snapshot(1, 0, None, None, None, True, False))
        self.assertTrue(collector.observe(engine(prompt=301, generation=21)).decoding)

    def test_weighted_per_engine_deltas_and_label_order(self):
        collector = Collector()
        x = '{model_name="x", engine="0"}'
        y = '{model_name="x", engine="1"}'
        a = engine(x, running=1, waiting=2, kv=.3, prompt=3, ttft=(3, 5), itl=(3, 9))
        b = engine(y, running=3, waiting=1, kv=.8, generation=6, ttft=(8, 8), itl=(5, 13))
        self.assertEqual(collector.observe(a+b), Snapshot(4, 3, .8, None, None, False, False))
        c = engine('{engine="0",model_name="x"}', kv=0, prompt=4, ttft=(3.25, 6), itl=(3, 9))
        d = engine(y, kv=.25, generation=8, ttft=(8.75, 11), itl=(5.25, 15))
        self.assertEqual(collector.observe(d+c), Snapshot(0, 0, .25, 250, 125, True, True))
        self.assertEqual(collector.observe(c+d), Snapshot(0, 0, .25, None, None, False, False))

    def test_legacy_and_prometheus_extras(self):
        labels = r'{model_name="models/ab\"c,{}\\d\n"}'
        extra = (f"# TYPE vllm:time_per_output_token_seconds histogram\n"
                 f"vllm:num_requests_swapped{labels} 1.0\n"
                 f"vllm:time_per_output_token_seconds_bucket{{le=\"+Inf\"}} 3\n"
                 f"vllm:request_time_per_output_token_seconds_sum{labels} 83\n"
                 f"vllm:prompt_tokens_by_source_total{{source=\"x\"}} 40\n"
                 f"vllm:num_requests_waiting_by_reason{{reason=\"deferred\"}} 1\n"
                 "unrelated_info{a=\"b\"} NaN\n")
        collector = Collector()
        collector.observe(engine(labels, old=True, itl=(1, 10), kv=1) + extra)
        now = engine(labels, waiting=3, old=True, itl=(1.03, 12), kv=.6) + extra
        result = collector.observe(now)
        self.assertEqual((result.waiting, result.kv_fraction), (4, .6))
        self.assertAlmostEqual(result.itl_ms, 15)

    def test_aliases_and_exponents(self):
        text = engine(running="1.2e+01", generation="3E1", kv="5e-2")
        text = text.replace("vllm:", "vllm_").replace("_total", "")
        self.assertEqual(Collector().observe(text), Snapshot(12, 0, .05, None, None, False, False))

    def test_reject_invalid_partial_and_duplicate(self):
        good = engine('{model_name="x",engine="0"}')
        for bad in [
            "", "garbage", "# TYPE vllm:prompt_tokens_total counter\n",
            "vllm:unsupported 0\n", "vllm:num_requests_running 0\nvllm:num_requests_waiting 0\n",
            good.replace("num_requests_waiting", "some_new_name"),
            good + 'vllm:num_requests_running{engine="0",model_name="x"} 0\n',
            good + 'vllm:num_requests_running 0\n',
            good + engine(), engine() + "vllm:prompt_tokens 0\n",
            engine('{a="0",a="1"}'), engine('{a="not closed}'), engine('{a="x"b="y"}'),
            engine('{a="bad\\q"}'), engine(running=1.5), engine(waiting=-1),
            engine(prompt="1e100"), engine(generation="NaN"), engine(kv="+Inf"),
            engine(kv=1.5), engine(kv=-.1), engine(ttft=(1, 0)), engine(itl=(-1, 1)),
            engine() + "vllm:time_to_first_token_seconds_sum 0\n",
            engine() + "vllm:inter_token_latency_seconds_count 1\n",
            engine() + "vllm:num_requests_running{} 2.0 garbage\n",
            engine() + "vllm:gpu_cache_usage_perc 0.1\nvllm:kv_cache_usage_perc 0.2\n",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Collector().observe(bad)

    def test_restart_is_not_idle_and_recovers(self):
        a, b = '{engine="0"}', '{engine="1"}'
        collector = Collector()
        collector.observe(engine(a, prompt=80) + engine(b, prompt=300))
        changed = engine(a, prompt=0) + engine(b, prompt=500)
        with self.assertRaises(ValueError):
            collector.observe(changed)  # aggregate increased despite engine 0 restart
        self.assertTrue(collector.observe(engine(a, prompt=2) + engine(b, prompt=500)).prefill)
        with self.assertRaises(ValueError):
            collector.observe(engine(b, prompt=500))
        self.assertFalse(collector.observe(engine(b, prompt=500)).prefill)
        collector = Collector()
        collector.observe("process_start_time_seconds 100\n" + engine())
        with self.assertRaises(ValueError):
            collector.observe("process_start_time_seconds 101\n" + engine(prompt=10))

    def test_broken_histogram_recovery(self):
        collector = Collector()
        collector.observe(engine(ttft=(1, 1)))
        with self.assertRaises(ValueError):
            collector.observe(engine(ttft=(2, 1)))
        self.assertEqual(collector.observe(engine(ttft=(2, 3))).ttft_ms, 500)
        with self.assertRaises(ValueError):
            collector.observe(engine(ttft=(0, 0)))
        self.assertEqual(collector.observe(engine(ttft=(.1, 1))).ttft_ms, 100)


class Wire:
    def __init__(self, response):
        self.response = response
        self.destination = None
        self.request = bytearray()
        self.closed = False
        self.interrupted = threading.Event()

    def connect(self, address):
        self.destination = address

    def sendall(self, data):
        self.request.extend(data)

    def makefile(self, mode):
        if self.response is None:
            class Delayed(io.BytesIO):
                def readline(stream, *args):
                    self.interrupted.wait(1)
                    raise TimeoutError
            return Delayed()
        return io.BytesIO(self.response)

    def settimeout(self, value):
        self.timeout = value

    def shutdown(self, how):
        self.interrupted.set()

    def close(self):
        self.closed = True


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.factory = self.enterContext(patch("vllm_signals.socket.socket"))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")))

    def test_direct_and_no_proxy(self):
        self.factory.return_value = wire = Wire(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nok\n")
        with patch.dict(os.environ, {"HTTP_PROXY": "http://secret.invalid", "NO_PROXY": ""}):
            self.assertEqual(read_metrics("http://localhost:8100/metrics", .5), "ok\n")
        self.assertEqual(wire.destination, ("127.0.0.1", 8100))
        self.assertTrue(wire.request.startswith(b"GET /metrics HTTP/1.1\r\n"))
        self.assertNotIn(b"secret", wire.request)
        self.assertTrue(wire.closed)

    def test_bearer_only_to_localhost_or_verified_https(self):
        for url, token in (("http://192.0.2.1/metrics", "fixture"), ("http://127.0.0.1", "bad\r\nHost: inject"),
                           ("http://127.0.0.1", "")):
            with self.assertRaises(ValueError):
                read_metrics(url, .4, allow_remote=True, bearer=token)
        self.factory.assert_not_called()
        self.factory.return_value = wire = Wire(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nok\n")
        self.assertEqual(read_metrics("http://127.0.0.1/metrics", .5, bearer="fixture"), "ok\n")
        self.assertIn(b"Authorization: Bearer fixture\r\n", wire.request)

    def test_https_remote_explicit_and_ipv6(self):
        self.factory.return_value = wire = Wire(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                                                b"3\r\nok\n\r\n0\r\n\r\n")
        with patch("vllm_signals.ssl.create_default_context") as context:
            context.return_value.wrap_socket.return_value = wire
            read_metrics("https://192.0.2.1/metrics", 1, allow_remote=True)
            context.return_value.wrap_socket.assert_called_once_with(wire, server_hostname="192.0.2.1")
        self.assertEqual(wire.destination, ("192.0.2.1", 443))
        self.assertEqual(read_metrics("http://[::1]:8000/metrics", 1), "ok\n")
        self.factory.assert_called_with(socket.AF_INET6, socket.SOCK_STREAM)

    def test_reject_unsafe_before_open(self):
        for url in ["file:///etc/hosts", "http://localhost.secret/metrics", "http://name:secret@localhost/",
                    "http://127.0.0.1/?secret", "http://127.0.0.1/#secret", "http://[::1]secret/",
                    "http://127.0.0.1:0/", "http://localhost:secret", "http://127.0.0.1\r\nsecret",
                    "http://169.254.169.254/", "https://[::ffff:192.0.2.1]/metrics"]:
            with self.subTest(url=url), self.assertRaises(ValueError) as error:
                read_metrics(url, .5)
            self.assertNotIn("secret", str(error.exception))
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                read_metrics("http://127.0.0.1", timeout)
        self.factory.assert_not_called()

    def test_bad_http_status_frames_and_body(self):
        for wire in [b"302 Found\r\nLocation: http://secret\r\n\r\n", b"500 Error\r\n\r\nsecret\n",
                     b"200 OK\r\nContent-Encoding: gzip\r\n\r\nz\n",
                     b"200 OK\r\nContent-Length: 4\r\n\r\nok\n",
                     b"200 OK\r\nContent-Length: 3000000\r\n\r\n",
                     b"200 OK\r\n\r\n" + b"x" * (2 * 1024 * 1024) + b"\n",
                     b"200 OK\r\n\r\n\xff\n", b"200 OK\r\n\r\npartial", b"secret\r\n"]:
            self.factory.reset_mock()
            self.factory.return_value = Wire(b"HTTP/1.1 " + wire)
            with self.subTest(wire=wire[:30]), self.assertRaises(ValueError) as error:
                read_metrics("http://localhost/metrics", .5)
            self.assertNotIn("secret", str(error.exception))
            self.assertEqual(self.factory.call_count, 1)

    def test_deadline_interrupts_slow_headers(self):
        self.factory.return_value = wire = Wire(None)
        with self.assertRaises(ValueError):
            read_metrics("http://localhost/metrics", .05)
        self.assertTrue(wire.interrupted.is_set())


if __name__ == "__main__":
    unittest.main()
