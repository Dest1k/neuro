# SPDX-License-Identifier: MIT
"""Contracts for bounded notification waits and observer failure handling."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wait307 import _read_verified, notify_wait, run_suite

BENCH = os.environ.get("WAIT307_BENCH")
WORKER = os.environ.get("WAIT307_WORKER")


class Wait307Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def progress299():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    def test_absolute_deadline_and_original_sleep_fallback(self):
        class Observer:
            tails = {11: ("0", None)}
        observer = Observer()
        now = [0]
        timeouts = []
        def select(_read, _write, _except, timeout):
            timeouts.append(timeout)
            return [], [], []
        status, _ = notify_wait(observer, "0", 5_000_000,
            clock=lambda: now[0], select_fn=select)
        self.assertEqual(status, "timeout")
        self.assertEqual(timeouts, [0.005])

        sleeps = []
        def failed(*_args):
            raise OSError("synthetic observer failure")
        status, error = notify_wait(observer, "0", 5_000_000,
            clock=lambda: now[0], select_fn=failed, sleep_fn=sleeps.append)
        self.assertEqual(status, "fallback")
        self.assertEqual(error, "OSError")
        self.assertEqual(sleeps, [0.005])

        late_sleeps = []
        def late_failure(*_args):
            now[0] += 4_000_000
            raise OSError("late observer failure")
        status, error = notify_wait(observer, "0", 5_000_000,
            clock=lambda: now[0], select_fn=late_failure,
            sleep_fn=late_sleeps.append)
        self.assertEqual(status, "fallback")
        self.assertEqual(late_sleeps, [0.001])

    @unittest.skipUnless(BENCH and WORKER,
                         "set WAIT307_BENCH and WAIT307_WORKER to pinned sources")
    def test_contracts_and_alternating_cost(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            report = run_suite(BENCH, WORKER, temp)
        self.assertEqual(report["schema"], "wait307.v1")
        self.assertEqual(len(report["contracts"]), 8)
        names = {row["scenario"] for row in report["series"]}
        self.assertEqual(names, {"immediate", "before-first-sleep",
                                 "beyond-two-sleeps", "staggered"})
        for scenario in report["series"]:
            self.assertEqual(len(scenario["trials"]), 18)
            for trial in scenario["trials"]:
                self.assertGreaterEqual(trial["total_ns"], trial["wait_ns"])
            variants = {row["variant"] for row in scenario["results"]}
            self.assertEqual(variants, {"original", "notify", "poll"})
            for row in scenario["results"]:
                self.assertGreaterEqual(row["loops"], 1)
                self.assertGreaterEqual(row["reads"], 4)
                self.assertGreaterEqual(row["total_ms"], 0)
                self.assertGreaterEqual(row["setup_ms"], 0)
                self.assertGreaterEqual(row["cleanup_ms"], 0)
                self.assertEqual(row["fallbacks"], 0)


if __name__ == "__main__":
    unittest.main()
