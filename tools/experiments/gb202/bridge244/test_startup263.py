# SPDX-License-Identifier: MIT
"""Lazy startup, actual data and observer loss without inference exceptions."""
import errno
import importlib.util
import multiprocessing
import os
from pathlib import Path
import secrets
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotAdapter, SnapshotReader, _writer_address
from callback260 import stats
from startup263 import LazyShadowLogger

GENERATION = 0x263


def reader_worker(channel, generation, connection):
    reader = SnapshotReader(channel, generation)
    connection.send("ready")
    reader.wait_readable(5)
    result = reader.read()
    connection.send("received" if result.valid else result.error)
    reader.close()
    connection.send("closed")
    connection.close()


class Startup263Tests(unittest.TestCase):
    def setUp(self):
        self.channel = f"startup263-{os.getpid()}-{secrets.token_hex(6)}"

    def test_missing_reader_is_unavailable_once_without_idle(self):
        observer = LazyShadowLogger(self.channel, GENERATION)
        self.assertEqual(observer.status, "declared")
        self.assertEqual(observer.attempts, 0)
        self.assertFalse(observer.record(stats(), stats()))
        self.assertEqual(observer.status, "unavailable")
        self.assertEqual(observer.attempts, 1)
        self.assertEqual(observer.published, 0)
        self.assertFalse(observer.record(stats(1), stats(1)))
        self.assertEqual(observer.attempts, 1)
        self.assertEqual(observer.status, "unavailable")

    def test_invalid_configuration_does_not_escape(self):
        observer = LazyShadowLogger(None, GENERATION)
        self.assertFalse(observer.record(stats(), stats()))
        self.assertEqual(observer.status, "invalid_config")
        self.assertEqual(observer.attempts, 1)
        self.assertEqual(observer.published, 0)
        self.assertFalse(observer.record(stats(1), stats(1)))
        self.assertEqual(observer.attempts, 1)

    def test_actual_start_then_lost_reader(self):
        parent, child = multiprocessing.Pipe(False)
        process = multiprocessing.get_context("spawn").Process(
            target=reader_worker, args=(self.channel, GENERATION, child))
        process.start()
        self.addCleanup(lambda: process.is_alive() and process.terminate())
        self.assertEqual(parent.recv(), "ready")
        observer = LazyShadowLogger(self.channel, GENERATION)
        self.assertTrue(observer.record(stats(), stats()))
        self.assertEqual(observer.status, "active")
        self.assertEqual(observer.published, 1)
        self.assertEqual(parent.recv(), "received")
        self.assertEqual(parent.recv(), "closed")
        process.join(5)
        self.assertEqual(process.exitcode, 0)
        self.assertFalse(observer.record(stats(1), stats(1)))
        self.assertEqual(observer.status, "lost")
        self.assertEqual(observer.published, 1)
        observer.close()
        self.assertEqual(observer.status, "closed")
        self.assertFalse(observer.record(stats(2), stats(2)))
        parent.close()

    def test_second_writer_cannot_overlap_or_stop_the_first(self):
        reader = SnapshotReader(self.channel, GENERATION)
        self.addCleanup(reader.close)
        first = LazyShadowLogger(self.channel, GENERATION)
        second = LazyShadowLogger(self.channel, GENERATION)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.assertTrue(first.record(stats(), stats()))
        self.assertFalse(second.record(stats(10), stats(10)))
        self.assertEqual(second.status, "unavailable")
        self.assertEqual(second.published, 0)
        second.close()
        self.assertTrue(first.record(stats(1), stats(1)))
        result = reader.read()
        self.assertTrue(result.valid, result.error)
        self.assertEqual(result.snapshot.sequence, 2)
        self.assertEqual(result.snapshot.stats["iteration_index"], 1)
        self.assertEqual(result.snapshot.kind, "snapshot")
        self.assertEqual(result.snapshot.generation, GENERATION)
        self.assertEqual(result.snapshot.engine_index, 0)
        self.assertTrue(first.record(stats(2), stats(2)))
        self.assertTrue(reader.read().valid)
        first.close()
        self.assertEqual(reader.read().error, "stop")

    def test_writer_identity_includes_engine_and_generation(self):
        reader = SnapshotReader(self.channel, GENERATION)
        self.addCleanup(reader.close)
        writers = [SnapshotAdapter(self.channel, GENERATION, engine_index=0),
                   SnapshotAdapter(self.channel, GENERATION, engine_index=1),
                   SnapshotAdapter(self.channel, GENERATION + 1, engine_index=1)]
        for writer in writers:
            self.addCleanup(writer.close)
        with self.assertRaises(OSError) as duplicate:
            SnapshotAdapter(self.channel, GENERATION, engine_index=1)
        self.assertEqual(duplicate.exception.errno, errno.EADDRINUSE)
        address = _writer_address("a" * 64, 2**63 - 1, 2**31 - 1)
        self.assertEqual(len(address.encode("ascii")), 101)

    def test_separate_plugin_and_entry_point(self):
        import tomllib
        manifest = tomllib.loads(Path(__file__).with_name("pyproject.toml").read_text())
        self.assertEqual(manifest["project"]["entry-points"]["vllm.stat_logger_plugins"]["startup263"],
                         "startup263_plugin:Startup263StatLogger")
        path = Path(__file__).with_name("startup263_plugin.py")
        spec = importlib.util.spec_from_file_location("startup263_plugin_test", path)
        module = importlib.util.module_from_spec(spec)
        fake = SimpleNamespace(StatLoggerBase=type("StatLoggerBase", (), {}))
        with patch.dict(sys.modules, {"vllm.v1.metrics.loggers": fake}):
            spec.loader.exec_module(module)
        self.assertTrue(issubclass(module.Startup263StatLogger, fake.StatLoggerBase))

        with patch.dict(os.environ, {"NEURO_BRIDGE244_CHANNEL": self.channel,
                                     "NEURO_BRIDGE244_GENERATION": str(GENERATION)}):
            plugin = module.Startup263StatLogger(object())
        self.addCleanup(plugin.close)
        self.assertFalse(plugin.record(stats(), stats()))
        self.assertEqual(plugin.observer.status, "unavailable")
        plugin.log_engine_initialized()


if __name__ == "__main__":
    unittest.main()
