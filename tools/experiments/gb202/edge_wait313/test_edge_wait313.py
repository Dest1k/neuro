# SPDX-License-Identifier: MIT
"""Contracts for EDGEWAIT313 raw trials and the WAIT307 evaluation retraction."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edge_wait313 import (_read_verified, initial_case, load_edge, notify_wait,
                          summarize, variant)

BENCH = os.environ.get("EDGEWAIT313_BENCH")
WORKER = os.environ.get("EDGEWAIT313_WORKER")

class EdgeWait313Tests(unittest.TestCase):
    def test_source_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            source = Path(temp) / "worker25.py"
            source.write_bytes(b"def progress299():\n    pass\n")
            with self.assertRaises(ValueError):
                _read_verified(source, "0" * 64)

    def test_late_observer_failure_uses_only_remaining_budget(self):
        class Observer:
            tails = {11: ("0", None)}
        now = [0]
        sleeps = []
        def failed(*_args):
            now[0] += 4_000_000
            raise OSError("late failure")
        status, error = notify_wait(Observer(), "0", 5_000_000,
            clock=lambda: now[0], select_fn=failed, sleep_fn=sleeps.append)
        self.assertEqual(status, "fallback")
        self.assertEqual(error, "OSError")
        self.assertEqual(sleeps, [0.001])

    def test_previous_numeric_evaluation_is_retracted(self):
        report = json.loads((Path(__file__).resolve().parents[4]
                             / "reports" / "wait307-20261224.json").read_text())
        self.assertEqual(report["performance_conclusion"],
                         "retracted_unsupported_evaluation")
        self.assertFalse(report["retraction"]["primary_pairs_preserved"])
        self.assertIn("retracted_unsupported_series", report)
        self.assertNotIn("series", report)
        self.assertLess(report["retraction"]["invalid_example"]["total_ms"],
                        report["retraction"]["invalid_example"]["wait_ms"])

    @unittest.skipUnless(BENCH and WORKER,
                         "set EDGEWAIT313_BENCH and EDGEWAIT313_WORKER to pinned sources")
    def test_unterminated_tail_is_not_readiness(self):
        wait = load_edge(BENCH, WORKER)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            _report, _outputs, _begin = initial_case(Path(temp))
            outputs = {key: Path(temp) / key / "output" for key in _outputs}
            for key, path in outputs.items():
                suffix = b"NPROG1 1007 61440 0" if key == "0" else b"NPROG1 1007 61440 0\n"
                path.write_bytes(path.read_bytes() + suffix)
            completed = []
            def finish_lf():
                path = outputs["0"]
                path.write_bytes(path.read_bytes() + b"\n")
                completed.append(time.perf_counter_ns())
            timer = threading.Timer(0.01, finish_lf)
            timer.start()
            counts = variant(wait, "original", outputs, 1005,
                             poll_seconds=0.001, observer=None, cost_iterations=0)
            timer.join()
            self.assertTrue(outputs["0"].read_bytes().endswith(b"\n"))
            self.assertEqual(len(completed), 1)
            self.assertGreaterEqual(counts["detected_ns"], completed[0])

    def test_raw_pairs_summary_and_replay(self):
        report = json.loads((Path(__file__).resolve().parents[4]
                             / "reports" / "edge-wait313-20261224.json").read_text())
        self.assertEqual(report["schema"], "edge_wait313.v1")
        coverage = report["order_coverage"]
        self.assertEqual(coverage["mode"], "all_six_permutations_once")
        self.assertTrue(coverage["raw_order_preserved"])
        self.assertEqual(len({tuple(order) for order in coverage["orders"]}), 6)
        self.assertEqual(coverage["second_position_counts"],
                         {"original": 2, "poll": 2, "notify": 2})
        self.assertEqual(len(report["series"]), 8)
        for series in report["series"]:
            self.assertEqual(series["summary"], summarize(series["raw"]))
            self.assertEqual(len(series["raw"]), 18)
            self.assertEqual(set(series["summary"]), {"original", "poll", "notify"})
            self.assertTrue(all(series["replay"].values()))
            self.assertGreaterEqual(series["observer_setup_ms"], 0)
            self.assertGreaterEqual(series["observer_cleanup_ms"], 0)
            for row in series["raw"]:
                self.assertEqual(row["cycle_ns"],
                                 row["start_ns"] + row["wait_ns"] + row["join_ns"])
                self.assertGreaterEqual(row["wait_ns"], 0)
                self.assertGreaterEqual(row["detect_delay_ns"], 0)
                self.assertGreaterEqual(row["cpu_ns"], 0)
                self.assertGreaterEqual(row["check_ns"], 0)
                self.assertEqual(row["ready_calls"], row["current_calls"])
                self.assertEqual(row["ready_calls"], row["loops"])
                self.assertGreaterEqual(row["loops"], 1)
                self.assertGreaterEqual(row["reads"], 4)
            for values in series["summary"].values():
                self.assertGreater(values["wait_ms"], 0)
                self.assertGreaterEqual(values["cycle_ms"], values["wait_ms"])


if __name__ == "__main__":
    unittest.main()
