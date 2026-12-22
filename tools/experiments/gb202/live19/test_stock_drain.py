"""Independent of operator paths, devices and service state."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stock_drain import resume_sequence, thaw_sample, thaw_settled


class DrainTest(unittest.TestCase):
    def setUp(self):
        self.ok = dict(complete=True, busy=False, clients=None, active=0, queued=0,
                       unknown=0, paused=False, frozen=0)
        self.ready = dict(miner_generation=11, miner_error=None, miner_retry_attempt=0,
                          srb_state="running", miner_paused=False, miner_pause_mode=None)

    def test_resume_not_process_generation(self):
        first = thaw_sample(self.ready, 10)
        last = thaw_sample(dict(self.ready, miner_generation=12), first[0])
        self.assertFalse(thaw_settled(first, last, 0, 0, self.ok))
        self.assertTrue(thaw_settled(last, last, 0, 0, self.ok))
        self.assertRaises(ValueError, thaw_settled, last, first, 0, 0, self.ok)
        for value in (10, -1, True, 11., "11", None):
            self.assertRaises(ValueError, resume_sequence, value, 11)

    def test_thaw_is_wait_only(self):
        for label, paused, mode in (("starting", False, None),
                                    ("paused", True, "freeze"), ("paused", True, "hot")):
            s = dict(self.ready, srb_state=label, miner_paused=paused, miner_pause_mode=mode)
            pair = thaw_sample(s, 10)
            self.assertFalse(thaw_settled(pair, pair, 0, 0, self.ok))
        pair = thaw_sample(dict(self.ready, srb_state="paused"), 10)
        self.assertTrue(thaw_settled(pair, pair, 0, 0, self.ok))
        for side in ((2, 2), (2, 1), (1, 0), (0, 1)):
            self.assertFalse(thaw_settled(pair, pair, *side, self.ok))
        for stalled in (dict(frozen=1), dict(paused=True)):
            self.assertFalse(thaw_settled(pair, pair, 0, 0, dict(self.ok, **stalled)))

    def test_incomplete_or_busy_is_a_fault(self):
        for change in (dict(complete=False), dict(busy=True), dict(active=1), dict(queued=1),
                       dict(unknown=1), dict(clients=1), dict(paused=0), dict(frozen=False)):
            self.assertRaises(ValueError, thaw_settled, (11, True), (11, True), 0, 0,
                              dict(self.ok, **change))
        for change in (dict(miner_error="failed"), dict(miner_retry_attempt=1),
                       dict(srb_state="stopped"), dict(miner_paused=True),
                       dict(miner_pause_mode="freeze")):
            self.assertRaises(ValueError, thaw_sample, dict(self.ready, **change), 10)


if __name__ == "__main__":
    unittest.main()
