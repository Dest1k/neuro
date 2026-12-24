"""ACCEPT31. Replay a bounded drain failure on a synthetic gateway."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from window_budget import ARCHIVE
from test_account68 import Feed, PID, GEN, Phases

SECOND = 10**9
CUTOFF = 25 * SECOND
LEASE_START = 1_126_572_625
FIRST_REOPENED = LEASE_START + 23_962_461_346
FINAL_CHECK = LEASE_START + 46_434_398_234


class DrainTimeout(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.a = self.feed.admission
        self.a.revision = 8
        self.a.admitted, self.a.completed, self.a.unknown = 1209, 1200, 9
        prepared = self.feed()
        for _ in range(25):
            self.a.finish(self.feed.request(), True)
        self.token = self.feed.request()
        self.feed.at = LEASE_START - 497435 - 1_000_000
        self.path = Phases(PID, GEN, self.feed, window=ARCHIVE, prepared=prepared)
        self.feed.interval = [LEASE_START, 120 * SECOND]
        self.feed.at = LEASE_START + 2400499 - 1_000_000
        self.assertEqual(self.path.step(lease=tuple(self.feed.interval)), "draining")
        self.assertEqual(self.a.decide(lambda: (self.feed.interval, b"503")), (None, b"503"))

    def sample_before(self, until):
        # Synthetic 10 ms gaps, below the strict 50 ms sampling limit.
        while self.feed.at + 10_000_000 < until:
            self.feed.at += 9_000_000
            self.assertEqual(self.path.step(), "draining")

    def wait_to_deadline(self):
        self.sample_before(CUTOFF)
        self.assertEqual(CUTOFF - LEASE_START, 23_873_427_375)
        self.assertEqual(self.path.last["active"], 1)
        self.assertEqual(self.path.last["revision"], 9)
        self.assertEqual(self.path.last["admitted"], 1235)
        self.assertEqual(self.path.last["completed"], 1225)
        with self.assertRaises(ValueError):
            _ = self.path.isolated

    def test_delivery_after_reopening(self):
        self.wait_to_deadline()
        self.feed.interval = None
        self.feed.at = FIRST_REOPENED - 1_000_000
        first = self.feed()[0]
        self.assertEqual((first["revision"], first["active"]), (10, 1))
        self.assertEqual((first["admitted"], first["completed"]), (1235, 1225))
        # One possible order. The exact delivery instant was not sampled.
        for _ in range(2):
            self.a.finish(self.feed.request(), True)
        self.a.finish(self.token, True)
        self.feed.at = FINAL_CHECK - 1_000_000
        final = self.feed()[0]
        self.assertEqual((final["admitted"], final["completed"], final["active"]), (1237, 1228, 0))
        self.assertEqual(first["unknown"], 9)
        self.assertEqual(final["unknown"], 9)
        self.assertLess(CUTOFF, first["at"])
        self.assertLess(first["at"], final["at"])

    def test_timeout_does_not_authorize_headers(self):
        self.wait_to_deadline()
        with self.assertRaises(ValueError):
            self.path.step("headers")

    def test_late_delivery_with_admission_still_closed(self):
        # Counterfactual only. Keep the same request through the old deadline
        # and model its acknowledgement at the upper observed time bound.
        self.wait_to_deadline()
        self.sample_before(FINAL_CHECK - 1_000_000)
        self.a.finish(self.token, True)
        self.feed.pending = 1
        self.feed.at = FINAL_CHECK - 2_000_000
        self.assertEqual(self.path.step(), "draining")
        self.feed.pending = 0
        self.assertEqual(self.path.step(), "idle")
        idle = self.path.isolated
        self.assertEqual((idle["at"], idle["admitted"], idle["completed"], idle["unknown"]),
                         (FINAL_CHECK, 1235, 1226, 9))
        self.assertEqual(LEASE_START + 55 * SECOND - idle["at"], 8_565_601_766)

    def test_ambiguous_finish_must_stop(self):
        self.a.finish(self.token, False)
        with self.assertRaises(ValueError):
            self.path.step()

    def test_wait_for_delivery_ack(self):
        self.a.finish(self.token, True)
        self.feed.pending = 1
        self.assertEqual(self.path.step(), "draining")
        with self.assertRaises(ValueError):
            _ = self.path.isolated
        self.feed.pending = 0
        self.assertEqual(self.path.step(), "idle")
        self.assertEqual(self.path.isolated["completed"], 1226)


if __name__ == "__main__":
    unittest.main()
