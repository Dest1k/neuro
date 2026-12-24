# SPDX-License-Identifier: MIT
"""Frontend callback and independent failure-path checks on local CPU."""
import multiprocessing
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from callback260 import measure, receive, run_scenario


class Callback260Tests(unittest.TestCase):
    def test_active_reader_and_empty_callback_are_separate(self):
        result = run_scenario("paced", 100)
        self.assertEqual(result["baseline"]["callback"]["count"], 100)
        self.assertEqual(result["measured"]["callback"]["count"], 100)
        self.assertEqual(result["measured"]["socket_accepted"], 100)
        self.assertEqual(result["reader_received"], 100)
        self.assertEqual(result["reader_processed"], 100)
        self.assertEqual(result["reader_outcome"], "drained")
        self.assertIsNone(result["measured"]["first_failure_index"])
        self.assertIsNone(result["measured"]["after_failure"])

    def test_unpaced_burst_accounts_for_rejected_datagrams(self):
        result = run_scenario("active", 500)
        m = result["measured"]
        accepted = m["socket_accepted"]
        self.assertEqual(m["callback"]["count"], accepted)
        self.assertLessEqual(result["reader_processed"], result["reader_received"])
        self.assertLessEqual(result["reader_received"], accepted + m["control_accepted"])
        if result["reader_outcome"] == "drained":
            self.assertEqual(result["reader_processed"], accepted)
        else:
            self.assertIn(result["reader_outcome"], ("backlog", "integrity", "unsupported"))
        self.assertEqual(accepted + int(m["first_failure_index"] is not None)
                         + (m["after_failure"] or {}).get("count", 0), 500)

    def test_failure_and_disabled_samples_do_not_move_success_median(self):
        class Fake:
            _closed = False

            def _publish(self, kind, stats):
                if stats == 1:
                    raise BlockingIOError(11, "full")

            def record(self, scheduler, iteration, engine_idx):
                if not self._closed:
                    try:
                        self._publish("snapshot", scheduler.iteration_details.iteration_index)
                    except OSError:
                        self._closed = True

        plugin = Fake()
        plugin._adapter = plugin
        with patch("callback260.time.perf_counter_ns", side_effect=[0, 40, 50, 150, 151, 152, 153, 154]):
            m = measure(plugin, 4)
        self.assertEqual((m["callback"]["count"], m["callback"]["p50_ns"]), (1, 40))
        self.assertEqual((m["first_failure_index"], m["first_failure_ns"]), (1, 100))
        self.assertEqual((m["after_failure"]["count"], m["after_failure"]["p50_ns"]), (2, 1))
        self.assertEqual(m["send_error"]["errno"], 11)
        self.assertEqual(plugin._publish, Fake._publish.__get__(plugin))

    def test_control_packet_is_not_a_successful_callback(self):
        with patch("callback260.stats", return_value=object()):
            result = run_scenario("active", 100)
        measured = result["measured"]
        self.assertIsNone(measured["callback"])
        self.assertEqual(measured["control_accepted"], 1)
        self.assertEqual(measured["socket_accepted"], 0)
        self.assertEqual(result["reader_outcome"], "unsupported")
        self.assertEqual(result["reader_received"], 1)
        self.assertEqual(result["reader_processed"], 0)

    def test_missing_worker_response_is_bounded(self):
        pipe = Mock()
        pipe.poll.return_value = False
        with self.assertRaises(TimeoutError):
            receive(pipe, .01)
        pipe.poll.assert_called_once_with(.01)
        pipe.recv.assert_not_called()

    def test_frontend_exception_invalidates_measurement(self):
        logger = Mock(_adapter=None)
        logger.record.side_effect = RuntimeError("escaped callback")
        with self.assertRaisesRegex(RuntimeError, "escaped callback"):
            measure(logger, 1)

    def test_overflow_has_first_failure_and_cheap_closed_path(self):
        result = run_scenario("slow", 5000)
        measured = result["measured"]
        self.assertIsNotNone(measured["first_failure_index"])
        self.assertIsNotNone(measured["first_failure_ns"])
        self.assertIsNotNone(measured["after_failure"])
        self.assertEqual(measured["after_failure"]["count"],
                         5000 - measured["first_failure_index"] - 1)
        self.assertEqual(measured["send_error"]["type"], "BlockingIOError")
        self.assertIsNotNone(measured["send_error"]["errno"])
        self.assertEqual(measured["callback"]["count"], measured["first_failure_index"])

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
        self.assertIsNone(measured["callback"])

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
