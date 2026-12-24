# SPDX-License-Identifier: MIT
"""Pinned r43 manager integration and source-validation checks on local CPU."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lifecycle279 import (_async_shutdown_references_logger, _read_verified,
                          run_probe)

LOGGERS = os.environ.get("R43_LOGGERS")
ASYNC_LLM = os.environ.get("R43_ASYNC_LLM")


class Lifecycle279Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected_before_execution(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "loggers.py"
            source.write_bytes(b"class StatLoggerManager:\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    def test_async_shutdown_reference_check_is_syntax_based(self):
        plain = (b"class AsyncLLM:\n    def shutdown(self):\n"
                 b"        self.engine_core.shutdown()\n")
        referenced = (b"class AsyncLLM:\n    def shutdown(self):\n"
                      b"        self.logger_manager.close()\n")
        self.assertFalse(_async_shutdown_references_logger(plain))
        self.assertTrue(_async_shutdown_references_logger(referenced))

    @unittest.skipUnless(LOGGERS and ASYNC_LLM,
                         "set R43_LOGGERS and R43_ASYNC_LLM to pinned sources")
    def test_pinned_r43_manager_lifecycle(self):
        report = run_probe(LOGGERS, ASYNC_LLM)
        self.assertEqual(report["discovery"],
                         "load_stat_logger_plugin_factories with stub registry")
        self.assertEqual(report["cold_start"],
                         {"status": "unavailable", "attempts": 1, "published": 0})
        self.assertEqual(report["full_snapshot"],
                         {"generation": 0x279, "engine_index": 0,
                          "kind": "snapshot", "sequence": 2})
        self.assertEqual(report["duplicate"],
                         {"status": "unavailable", "published": 0})
        self.assertTrue(report["duplicate_close_preserved_first"])
        self.assertEqual(report["source_loss"],
                         {"cached_valid_before_ttl": True, "after_ttl": "stale",
                          "observer_status": "lost"})
        self.assertEqual(report["frontend_callback_returns"], 6)
        self.assertFalse(report["manager_close_available"])
        self.assertFalse(report["async_shutdown_references_logger_manager"])


if __name__ == "__main__":
    unittest.main()
