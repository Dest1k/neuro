"""Bounded replay on a synthetic gateway. No service or device is used."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from window_budget import ARCHIVE
from test_account68 import Feed, PID, GEN, Phases

S = 10**9
T = 1_126_572_625
OLD_LIMIT = 25 * S
STILL_ACTIVE = T + 23_962_461_346
OBSERVED_DONE = T + 46_434_398_234
DRAIN_END = T + 55 * S


class Drain6(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.a = self.feed.admission
        self.a.revision = 8
        self.a.admitted, self.a.completed, self.a.unknown = 1209, 1200, 9
        prepared = self.feed()
        for _ in range(25):
            self.a.finish(self.feed.request(), True)
        self.token = self.feed.request()
        self.feed.at = T - 497435 - 1_000_000
        self.trace = self.bind(prepared)
        self.feed.interval = [T, T + 125 * S]
        self.feed.at = T + 2400499 - 1_000_000
        self.assertEqual(self.trace.step(lease=tuple(self.feed.interval)), "draining")
        self.assertEqual(self.a.decide(lambda: (self.feed.interval, b"503")), (None, b"503"))

    def bind(self, prepared):
        return Phases(PID, GEN, self.feed, window=ARCHIVE, prepared=prepared)

    def advance(self, instant):
        while self.feed.at + 10_000_000 < instant:
            self.feed.at += 9_000_000
            self.assertEqual(self.trace.step(), "draining")
        self.feed.at = instant - 1_000_000

    def observe(self, instant, *, completed=False, delivered=True, pending=0):
        self.advance(instant)
        if completed:
            self.a.finish(self.token, delivered)
        self.feed.pending = pending
        return self.trace.step()

    def test_upper_bound_is_inside_new_drain(self):
        self.assertEqual(self.observe(OLD_LIMIT), "draining")
        self.assertEqual(self.observe(STILL_ACTIVE), "draining")
        self.assertEqual(self.trace.last["active"], 1)
        self.assertEqual(self.observe(OBSERVED_DONE, completed=True), "idle")
        last = self.trace.last
        self.assertEqual((last["admitted"], last["completed"], last["unknown"]), (1235, 1226, 9))
        self.assertEqual(last["pending"], 0)
        self.assertEqual(DRAIN_END - last["at"], 8_565_601_766)

    def test_pending_through_cutoff(self):
        self.assertEqual(self.observe(OBSERVED_DONE, completed=True, pending=1), "draining")
        self.assertEqual(self.observe(DRAIN_END, pending=1), "draining")
        with self.assertRaises(ValueError):
            self.trace.step("headers")

    def test_unknown_during_closure(self):
        with self.assertRaises(ValueError):
            self.observe(OBSERVED_DONE, completed=True, delivered=False)

    def test_still_busy_at_deadline(self):
        self.assertEqual(self.observe(DRAIN_END), "draining")
        self.assertEqual(self.trace.last["active"], 1)
        self.assertEqual(self.trace.last["unknown"], 9)

    def test_missing_sample(self):
        self.feed.at += 50_000_000
        with self.assertRaises(ValueError):
            self.trace.step()

    def test_latest_return(self):
        # Budget offsets in ns. Account separately for process start and
        # table verification. This is a timing model, not an observed latency.
        for start in (1, T, 4*S-1):
            self.assertLess(start + 55*S + 5*S, 64*S)
            latest_alarm = 117*S + 250_000_000
            delete = latest_alarm + 2*S + S//2 + S
            confirm = delete + S//2
            for now in (start, start+1, start+55*S, 64*S-1):
                lease_end = start + 125*S
                timeout = ((lease_end-now)//S - 3)*S
                self.assertLess(delete, now+timeout)
                self.assertLess(now+timeout+2*S, lease_end)
            self.assertLess(confirm, 130*S)
            self.assertLess(165*S+30*S, 238*S)
            self.assertLess(265*S, start+300*S)


if __name__ == "__main__":
    unittest.main()
