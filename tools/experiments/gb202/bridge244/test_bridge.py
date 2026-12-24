# SPDX-License-Identifier: MIT
"""Synthetic local IPC only. No inference, request content, GPU or external network."""
import importlib.util
import multiprocessing
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import (MAX_READ, SnapshotAdapter, SnapshotReader,
                       _channel_address, _decode, _encode)

GENERATION = 0x244


def stats(index=0, **changes):
    details = SimpleNamespace(iteration_index=index, num_ctx_requests=0,
        num_ctx_tokens=0, num_generation_requests=1, num_generation_tokens=6,
        elapsed_ms=1.25, is_dummy=False)
    row = SimpleNamespace(num_running_reqs=1, num_waiting_reqs=0,
        num_skipped_waiting_reqs=0, kv_cache_usage=.5, iteration_details=details,
        iteration_timestamp=time.time())
    for name, value in changes.items():
        if name == "iteration_details":
            row.iteration_details = value
        else:
            setattr(row.iteration_details, name, value)
    return row


def independent_reader(channel, generation, connection):
    reader = SnapshotReader(channel, generation)
    connection.send("ready")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = reader.read()
        if result.valid:
            connection.send((True, result.snapshot.sequence, result.snapshot.stats["iteration_index"]))
            break
        if result.error != "no_data":
            connection.send((False, result.error))
            break
        time.sleep(.001)
    else:
        connection.send((False, "timeout"))
    reader.close()
    connection.close()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"

    def reader(self, **kwargs):
        reader = SnapshotReader(self.channel, GENERATION, **kwargs)
        self.addCleanup(reader.close)
        return reader

    def writer(self, **kwargs):
        writer = SnapshotAdapter(self.channel, GENERATION, **kwargs)
        self.addCleanup(writer.close)
        return writer

    def test_normal_exchange_preserves_only_numeric_aggregates(self):
        reader = self.reader()
        writer = self.writer()
        self.assertTrue(writer.record(stats(), stats()))
        result = reader.read()
        self.assertTrue(result.valid, result.error)
        self.assertEqual(result.snapshot.sequence, 1)
        self.assertEqual(result.snapshot.stats["iteration_index"], 0)
        self.assertEqual(result.snapshot.stats["generation_tokens"], 6)
        self.assertEqual(result.snapshot.stats["elapsed_ns"], 1_250_000)
        self.assertEqual(result.snapshot.stats["kv_ppm"], 500_000)
        self.assertNotIn("request_id", result.snapshot.stats)
        self.assertNotIn("permitted", result.snapshot.stats)

    def test_independent_process_reader(self):
        parent, child = multiprocessing.Pipe(False)
        process = multiprocessing.get_context("spawn").Process(
            target=independent_reader, args=(self.channel, GENERATION, child))
        process.start()
        self.assertEqual(parent.recv(), "ready")
        writer = self.writer()
        self.assertTrue(writer.record(stats(7), stats(7)))
        self.assertEqual(parent.recv(), (True, 1, 7))
        process.join(5)
        self.assertEqual(process.exitcode, 0)
        parent.close()

    def test_concurrent_writer_and_reader_do_not_tear_snapshots(self):
        reader = self.reader()
        writer = self.writer()
        failures = []

        def publish():
            for index in range(200):
                if not writer.record(stats(index), stats(index)):
                    failures.append(index)
                    return
                time.sleep(.0002)

        thread = threading.Thread(target=publish)
        thread.start()
        deadline = time.monotonic() + 5
        last = 0
        while last < 200 and time.monotonic() < deadline:
            result = reader.read()
            if result.valid:
                self.assertGreaterEqual(result.snapshot.sequence, last)
                self.assertEqual(result.snapshot.stats["iteration_index"],
                                 result.snapshot.sequence - 1)
                last = result.snapshot.sequence
            elif result.error != "no_data":
                self.fail(result.error)
            time.sleep(.0001)
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(last, 200)
        self.assertEqual(failures, [])

    def test_stop_is_terminal_and_crash_expires(self):
        reader = self.reader()
        writer = self.writer()
        writer.record(stats(), stats())
        writer.close()
        self.assertEqual(reader.read().error, "stop")

        self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"
        now = [1_000_000]
        reader = self.reader(clock=lambda: now[0], ttl_ns=50_000_000)
        writer = self.writer(clock=lambda: now[0], ttl_ns=50_000_000)
        writer.record(stats(), stats())
        writer.crash()
        self.assertTrue(reader.read().valid)
        now[0] += 50_000_000
        self.assertEqual(reader.read().error, "stale")

    def test_future_generation_epoch_and_gap_are_fail_closed(self):
        for case in ("future", "generation", "gap", "iteration"):
            with self.subTest(case=case):
                self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"
                now = [1_000_000]
                reader = self.reader(clock=lambda: now[0])
                if case == "generation":
                    writer = SnapshotAdapter(self.channel, GENERATION + 1)
                    self.addCleanup(writer.close)
                else:
                    writer = self.writer(clock=lambda: now[0] + (1 if case == "future" else 0))
                if case == "gap":
                    writer._sequence = 1
                if case == "iteration":
                    writer._last_iteration = 10
                self.assertEqual(writer.record(stats(), stats()), case != "iteration")
                self.assertIsNotNone(reader.read().error)
                if case == "iteration":
                    self.assertEqual(reader.read().error, "unsupported")

    def test_backlog_malformed_and_unsupported_fields(self):
        reader = self.reader()
        writer = self.writer()
        for index in range(MAX_READ + 1):
            self.assertTrue(writer.record(stats(index), stats(index)))
        self.assertEqual(reader.read().error, "backlog")

        self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"
        reader = self.reader()
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(probe.close)
        probe.bind(_channel_address(self.channel, ".probe"))
        probe.sendto(b"bad", _channel_address(self.channel))
        self.assertEqual(reader.read().error, "integrity")
        with self.assertRaises(ValueError):
            _decode(_encode(dict(version=True, kind="stop", generation=GENERATION,
                                 sequence=1, engine_index=0, source_time_ns=1, stats=None)))

        self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"
        reader = self.reader()
        writer = self.writer()
        self.assertTrue(writer.record(stats(iteration_details=None), stats()))
        result = reader.read()
        self.assertTrue(result.valid, result.error)
        self.assertEqual(result.snapshot.kind, "empty:no_details")

    def test_frontend_age_is_fail_closed(self):
        reader = self.reader(ttl_ns=50_000_000)
        writer = self.writer(ttl_ns=50_000_000)
        old = stats()
        old.iteration_timestamp = time.time() - 1
        self.assertFalse(writer.record(stats(), old))
        self.assertEqual(reader.read().error, "unsupported")

    def test_negative_scalars_do_not_round_to_zero(self):
        for case in ("kv_cache_usage", "elapsed_ms"):
            with self.subTest(case=case):
                self.channel = f"test-{os.getpid()}-{secrets.token_hex(6)}"
                reader = self.reader()
                writer = self.writer()
                row = stats()
                if case == "kv_cache_usage":
                    row.kv_cache_usage = -1e-12
                else:
                    row.iteration_details.elapsed_ms = -1e-12
                self.assertFalse(writer.record(row, row))
                self.assertEqual(reader.read().error, "unsupported")

    def test_no_data_is_not_idle_or_permission(self):
        reader = self.reader()
        result = reader.read()
        self.assertFalse(result.valid)
        self.assertEqual(result.error, "no_data")
        self.assertNotIn("permitted", result.snapshot.stats if result.snapshot else ())

    def test_stat_logger_plugin_entry_point_with_stub_interface(self):
        import tomllib
        manifest = tomllib.loads(Path(__file__).with_name("pyproject.toml").read_text())
        entry = manifest["project"]["entry-points"]["vllm.stat_logger_plugins"]["bridge244"]
        self.assertEqual(entry, "bridge244_plugin:BridgeStatLogger")

        fake = SimpleNamespace(StatLoggerBase=type("StatLoggerBase", (), {}))
        path = Path(__file__).with_name("bridge244_plugin.py")
        spec = importlib.util.spec_from_file_location("bridge244_plugin_test", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"vllm.v1.metrics.loggers": fake}):
            spec.loader.exec_module(module)
        self.assertTrue(issubclass(module.BridgeStatLogger, fake.StatLoggerBase))

        reader = self.reader()
        with patch.dict(os.environ, {"NEURO_BRIDGE244_CHANNEL": self.channel,
                                     "NEURO_BRIDGE244_GENERATION": str(GENERATION)}):
            plugin = module.BridgeStatLogger(SimpleNamespace())
        self.addCleanup(plugin.close)
        plugin.log_engine_initialized()
        plugin.record(stats(), stats(), engine_idx=0)
        self.assertTrue(reader.read().valid)


if __name__ == "__main__":
    unittest.main()
