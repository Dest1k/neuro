# SPDX-License-Identifier: MIT
import importlib.metadata
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit359


@unittest.skipUnless(os.getenv("NEURO_BRIDGE244_DIR"), "supply pinned bridge244 source")
class Kit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "observer"
        self.src = Path(os.environ["NEURO_BRIDGE244_DIR"])
        self.digest = kit359.build(self.src, self.dest)

    def test_pins_and_non_replacement(self):
        with self.assertRaises(FileExistsError):
            kit359.build(self.src, self.dest)
        bad = self.dest.parent / "bad"
        (self.dest / "startup263.py").write_bytes(b"")
        with self.assertRaises(ValueError):
            kit359.build(self.dest, bad)
        self.assertFalse(bad.exists())

    def test_metadata_and_transport(self):
        other = self.dest.parent / "other"
        self.assertEqual(self.digest, kit359.build(self.src, other))
        (dist,) = importlib.metadata.distributions(path=[str(self.dest)])
        (entry,) = dist.entry_points
        self.assertEqual((entry.name, entry.group), ("startup263", "vllm.stat_logger_plugins"))
        chan = secrets.token_hex(12)
        env = dict(NEURO_BRIDGE244_CHANNEL=chan, NEURO_BRIDGE244_GENERATION="359")
        with patch.dict(sys.modules, {"vllm.v1.metrics.loggers": NS(StatLoggerBase=object)}), \
                patch.object(sys, "path", [str(self.dest), *sys.path]), patch.dict(os.environ, env):
            for name in kit359.FILES:
                sys.modules.pop(name[:-3], None)
            cls = entry.load()
            from bridge244 import SnapshotReader
            with SnapshotReader(chan, 359) as reader:
                logger = cls(vllm_config=None)
                for i, prefill in enumerate((True, False)):
                    details = NS(iteration_index=i, num_ctx_requests=int(prefill),
                                 num_ctx_tokens=32 * prefill, num_generation_requests=int(not prefill),
                                 num_generation_tokens=6 * (not prefill), elapsed_ms=8.0, is_dummy=False)
                    sched = NS(num_running_reqs=1, num_waiting_reqs=0, num_skipped_waiting_reqs=0,
                               kv_cache_usage=0.1, iteration_details=details)
                    self.assertTrue(logger.record(sched, NS(iteration_timestamp=time.time())))
                    self.assertTrue(reader.wait_readable(0.1))
                    result = reader.read()
                    self.assertEqual(result.snapshot.stats["generation_tokens"], 6 * (not prefill))
            self.assertFalse(logger.record(sched, NS(iteration_timestamp=time.time())))
            self.assertEqual(logger.observer.status, "lost")


if __name__ == "__main__":
    unittest.main()
