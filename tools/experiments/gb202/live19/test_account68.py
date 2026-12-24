"""ACCOUNT68. Real Admission and Phases, simulated clock and pending count."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from gateway_admission3 import Admission
from window_budget import ARCHIVE
from phases import Phases

PID, GEN = 42, "a" * 32


class Feed:
    def __init__(self):
        self.admission = Admission()
        self.pending = self.at = 0
        self.interval = None

    def request(self):
        token, refusal = self.admission.decide(lambda: (self.interval, None))
        if refusal is not None:
            raise AssertionError("expected open admission")
        return token

    def __call__(self, pid=PID, generation=GEN):
        if (pid, generation) != (PID, GEN):
            raise AssertionError("wrong identity")
        self.at += 1_000_000
        row = self.admission.snapshot(self.interval, self.pending)
        row.update(at=self.at, pid=pid, generation=generation)
        return row, self.at - 1, self.at + 99

    def baseline(self):
        row, _, _ = self()
        # Model a previously verified historical count. No operator IO here.
        return dict(floor=dict(row, open=True),
                    reconciled=(PID, GEN, row["at"], row["unknown"]))

    def close(self, phases):
        self.interval = [self.at + 500_000, self.at + 110_000_000_000]
        return phases.step(lease=tuple(self.interval))


class Account68(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.admission = self.feed.admission
        for _ in range(2):
            self.admission.finish(self.feed.request(), False)
        self.base = self.feed.baseline()

    def bind(self):
        return Phases.from_floor(PID, GEN, self.feed, window=ARCHIVE, **self.base)

    def test_existing_request_drains_with_history_intact(self):
        token = self.feed.request()
        p = self.bind()
        self.assertEqual(self.feed.close(p), "draining")
        self.admission.finish(token, True)
        self.assertEqual(p.step(), "idle")
        self.assertEqual(p.step("headers"), "headers")
        self.assertEqual(p.last["unknown"], 2)

    def test_pending_alone_blocks_headers_without_changing_history(self):
        token = self.feed.request()
        p = self.bind()
        self.assertEqual(self.feed.close(p), "draining")
        self.admission.finish(token, True)
        self.feed.pending = 1
        self.assertEqual(p.step(), "draining")
        self.assertEqual((p.last["active"], p.last["pending"], p.last["unknown"]), (0, 1, 2))
        self.feed.pending = 0
        self.assertEqual(p.step(), "idle")
        self.assertEqual(p.last["unknown"], 2)

    def test_growth_invalidates_previous_baseline(self):
        self.admission.finish(self.feed.request(), False)
        with self.assertRaises(ValueError):
            self.bind()
        self.base = self.feed.baseline()
        p = self.bind()
        self.assertEqual(self.feed.close(p), "idle")
        self.assertEqual(p.last["unknown"], 3)

    def test_waiting_cannot_clear_active_work(self):
        self.feed.request()
        p = self.bind()
        self.assertEqual(self.feed.close(p), "draining")
        for _ in range(3):
            self.assertEqual(p.step(), "draining")
        with self.assertRaises(ValueError):
            p.step("headers")
        self.assertEqual(p.phase, "failed")

    def test_equal_totals_do_not_identify_which_request_finished(self):
        def history(first_complete):
            feed = Feed()
            a, b = feed.request(), feed.request()
            feed.admission.finish(a, first_complete)
            mid = feed()[0]
            feed.admission.finish(b, not first_complete)
            return mid, feed()[0]

        middle_a, end_a = history(True)
        middle_b, end_b = history(False)
        self.assertNotEqual(middle_a["unknown"], middle_b["unknown"])
        self.assertEqual(end_a, end_b)
        self.assertEqual((end_a["completed"], end_a["unknown"]), (1, 1))

    def test_cleared_history_fails_even_with_balanced_counts(self):
        # Fault injection only. Preserve totals so the unknown check is decisive.
        self.admission.completed += self.admission.unknown
        self.admission.unknown = 0
        with self.assertRaises(ValueError):
            self.bind()


if __name__ == "__main__":
    unittest.main()
