"""CPU checks for the public file-transfer observation, outside a live window."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from open_sample import open_sample


class OpenTests(unittest.TestCase):
    def setUp(self):
        self.ok = dict(benchmark_hold=False, model_hold=False, miner_resume_hold=False,
                       gpu_unknown=False, stop_failed=False, unknown=0, active=1, queued=1)
        self.pending = dict(self.ok, unknown=1)
        self.waits = []

    def test_no_delay_for_active_work(self):
        observe = Mock(return_value=("open", self.ok))
        self.assertEqual(open_sample(observe, self.waits.append), "open")
        observe.assert_called_once_with()
        self.assertFalse(self.waits)

    def test_only_the_new_observation_is_used(self):
        observe = Mock(side_effect=[("old", self.pending), ("fresh", self.ok)])
        self.assertEqual(open_sample(observe, self.waits.append), "fresh")
        self.assertEqual(self.waits, [1.05])

    def test_unresolved_stays_blocked(self):
        observe = Mock(return_value=("open", self.pending))
        with self.assertRaises(ValueError):
            open_sample(observe, self.waits.append)
        self.assertEqual(observe.call_count, 3)
        self.assertEqual(self.waits, [1.05, 1.05])

    def test_each_fault_stops_even_with_outstanding_work(self):
        for key in ("benchmark_hold", "model_hold", "miner_resume_hold", "gpu_unknown", "stop_failed"):
            observe = Mock(return_value=("bad", dict(self.pending, **{key: True})))
            with self.assertRaises(AssertionError):
                open_sample(observe, self.waits.append)
            observe.assert_called_once_with()
        self.assertFalse(self.waits)

    def test_read_failure_or_malformed_count_never_retried(self):
        for bad in (None, False, -1, "0"):
            with self.assertRaises(AssertionError):
                open_sample(lambda: ("bad", dict(self.ok, unknown=bad)), self.waits.append)
        observe = Mock(side_effect=[("old", self.pending), RuntimeError("site changed")])
        with self.assertRaises(RuntimeError):
            open_sample(observe, self.waits.append)
        self.assertEqual(observe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
