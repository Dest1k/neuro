# SPDX-License-Identifier: MIT
"""Exercise the local KIT1 socket with a stand-in CLI and no model or GPU."""
from collections import Counter
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


FAKE = '''import importlib.metadata
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace as NS

Path("started").write_text(json.dumps([sys.argv[1:], os.environ["PYTHONPATH"]]))
sys.modules["vllm.v1.metrics.loggers"] = NS(StatLoggerBase=object)
entry, = importlib.metadata.entry_points(group="vllm.stat_logger_plugins", name="startup263")
logger = entry.load()(vllm_config=None)
for i in range(2):
    details = NS(iteration_index=i, num_ctx_requests=1-i, num_ctx_tokens=32*(1-i),
                 num_generation_requests=i, num_generation_tokens=6*i,
                 elapsed_ms=8.0, is_dummy=False)
    stats = NS(num_running_reqs=1, num_waiting_reqs=0, num_skipped_waiting_reqs=0,
               kv_cache_usage=0.1, iteration_details=details)
    assert logger.record(stats, NS(iteration_timestamp=time.time()))
assert not any(k in sys.modules for k in ("vllm", "torch", "cupy"))
# Keep the stand-in alive until its finite reader has flushed the report.
_, status = os.waitpid(-1, 0)
assert os.waitstatus_to_exitcode(status) == 0
'''


@unittest.skipUnless(os.getenv("NEURO_KIT1"), "supply the checked KIT1 directory")
class Boot400(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = Path(os.environ["NEURO_KIT1"]).resolve(strict=True)
        self.report = self.root / "capture.ndjson"
        self.started = self.root / "started"
        shutil.copyfile(Path(__file__).with_name("boot400.py"), self.root / "boot400.py")
        fake = self.root / "vllm"
        fake.write_text(f"#!{sys.executable} -BS\n" + FAKE)
        fake.chmod(0o700)

    def launch(self, *args):
        env = dict(PATH=str(self.root), PYTHONPATH=str(self.root / "previous"),
                   CUDA_VISIBLE_DEVICES="", NEURO_BRIDGE244_GENERATION="400",
                   NEURO_BRIDGE244_CHANNEL=secrets.token_hex(16),
                   NEURO_CAPTURE_SECONDS="1.5", NEURO_CAPTURE_PATH=str(self.report))
        return subprocess.run([sys.executable, "-IB", "boot400.py", str(self.kit), *args],
                              env=env, cwd=self.root, capture_output=True, text=True, timeout=6)

    def test_capture(self):
        args = ["model with spaces", "--tensor-parallel-size", "4"]
        run = self.launch(*args)
        self.assertEqual(run.returncode, 0, run.stderr)
        argv, path = json.loads(self.started.read_text())
        self.assertEqual(argv, ["serve", *args, "--enable-logging-iteration-details"])
        self.assertIn(str(self.root / "previous"), path.split(os.pathsep))
        self.assertIn(str(self.kit), path.split(os.pathsep))
        self.assertEqual(stat.S_IMODE(self.report.stat().st_mode), 0o600)
        first, *rows = map(json.loads, self.report.read_text().splitlines())
        self.assertEqual((first["event"], first["generation"]), ("bound", 400))
        self.assertTrue(rows)
        self.assertEqual(rows.pop()["event"], "end")
        self.assertTrue(all(r["state"] == "HOLD" for r in [first, *rows]))
        phases = Counter()
        for row in rows:
            self.assertEqual(row["outcome"], "deadline")
            self.assertGreater(row["packets"], 0)
            phases.update(row["phases"])
        self.assertEqual(phases, {"prefill": 1, "decode": 1})

    def test_existing_capture(self):
        self.report.write_bytes(b"preserved")
        run = self.launch("model")
        self.assertNotEqual(run.returncode, 0)
        self.assertFalse(self.started.exists())
        self.assertEqual(self.report.read_bytes(), b"preserved")


if __name__ == "__main__":
    unittest.main()
