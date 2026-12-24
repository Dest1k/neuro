# SPDX-License-Identifier: MIT
"""Frontend callback and independent failure-path checks on local CPU."""
import multiprocessing
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from callback260 import run_scenario


class Callback260Tests(unittest.TestCase):
    def test_paced_reader_and_empty_callback_are_separate(self):
        result = run_scenario("paced", 100)
        self.assertEqual(result["baseline"]["callback"]["count"], 100)
        self.assertEqual(result["measured"]["callback"]["count"], 100)
        self.assertEqual(result["measured"]["socket_accepted"], 100)
        self.assertEqual(result["reader_processed"], 100)
        self.assertIsNone(result["measured"]["first_failure_index"])
        self.assertIsNone(result["measured"]["after_failure"])
        self.assertEqual(result["exceptions"], [])

    def test_unpaced_active_remains_bounded_and_fail_closed(self):
        result = run_scenario("active", 100)
        measured = result["measured"]
        self.assertEqual(result["baseline"]["callback"]["count"], 100)
        self.assertEqual(measured["callback"]["count"], 100)
        self.assertLessEqual(measured["socket_accepted"], 100)
        self.assertLessEqual(result["reader_processed"], measured["socket_accepted"])
        self.assertEqual(result["exceptions"], [])
        failure = measured["first_failure_index"]
        if failure is not None:
            remaining = 100 - failure - 1
            if remaining:
                self.assertEqual(measured["after_failure"]["count"], remaining)
            else:
                self.assertIsNone(measured["after_failure"])

    def test_overflow_has_first_failure_and_cheap_closed_path(self):
        result = run_scenario("slow", 200)
        measured = result["measured"]
        self.assertIsNotNone(measured["first_failure_index"])
        self.assertIsNotNone(measured["first_failure_ns"])
        self.assertIsNotNone(measured["after_failure"])
        self.assertEqual(measured["after_failure"]["count"],
                         200 - measured["first_failure_index"] - 1)
        self.assertEqual(measured["send_error"]["type"], "BlockingIOError")
        self.assertIsNotNone(measured["send_error"]["errno"])
        self.assertLess(measured["socket_accepted"], 200)
        self.assertEqual(result["exceptions"], [])

    def test_lost_reader_does_not_raise_into_frontend(self):
        result = run_scenario("lost", 100)
        measured = result["measured"]
        self.assertIsNotNone(measured["first_failure_index"])
        self.assertIsNotNone(measured["first_failure_ns"])
        self.assertIsNotNone(measured["after_failure"])
        self.assertEqual(measured["after_failure"]["count"],
                         100 - measured["first_failure_index"] - 1)
        self.assertEqual(measured["send_error"]["type"], "ConnectionRefusedError")
        self.assertIsNotNone(measured["send_error"]["errno"])
        self.assertLess(measured["socket_accepted"], 100)
        self.assertEqual(result["exceptions"], [])

    def test_constructor_failure_restores_process_and_environment(self):
        previous = dict(os.environ)
        with patch("callback260.plugin_class", side_effect=ConnectionRefusedError):
            with self.assertRaises(ConnectionRefusedError):
                run_scenario("active", 100)
        self.assertEqual(os.environ, previous)
        self.assertEqual(multiprocessing.active_children(), [])

    def test_readerless_start_is_not_averaged_with_runtime(self):
        result = run_scenario("startup_missing", 100)
        self.assertTrue(result["startup_error"])
        self.assertEqual(result["baseline"]["callback"]["count"], 100)
        self.assertNotIn("measured", result)


if __name__ == "__main__":
    unittest.main()
