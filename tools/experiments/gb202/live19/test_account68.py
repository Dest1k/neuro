"""ACCOUNT68 historical-unknown reconciliation on synthetic read3 sequences."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from phases import Phases

PID, GEN = 42, "a" * 32
LEASE = (1_500_000, 110_000_000_000)


def quiet(sample):
    return (sample["engine_idle"] is True
            and all(sample[key] == 0 for key in ("queued", "active", "unknown", "clients")))


def coordinator(**changes):
    return dict(engine_idle=True, queued=0, active=0, unknown=0, clients=0) | changes


class Feed:
    def __init__(self, unknown):
        self.at = 0
        self.row = dict(pid=PID, generation=GEN, interval=None, revision=17,
                        admitted=6 + unknown, completed=4, active=2,
                        refused=1, unknown=unknown, pending=1)

    def __call__(self, pid, generation):
        if (pid, generation) != (PID, GEN):
            raise AssertionError("wrong identity")
        self.at += 1_000_000
        return dict(self.row, at=self.at), self.at - 1, self.at + 99


def case(unknown):
    feed = Feed(unknown)
    floor = dict(at=100_000, open=True, interval=None, revision=17,
                 admitted=4 + unknown, completed=3, active=1,
                 pending=1, refused=1, unknown=unknown)
    proof = (PID, GEN, floor["at"], unknown)
    return feed, floor, proof


def close(feed, phases):
    feed.row.update(interval=list(LEASE), revision=18)
    return phases.step(lease=LEASE)


class Account68(unittest.TestCase):
    def test_completed_history_reconciles_before_headers(self):
        feed, floor, proof = case(2)
        p = Phases.from_floor(PID, GEN, feed, floor=floor, reconciled=proof)
        self.assertTrue(quiet(coordinator()))
        self.assertEqual(close(feed, p), "draining")
        feed.row.update(completed=6, active=0, pending=0)
        self.assertEqual(p.step(), "idle")
        self.assertEqual(p.step("headers"), "headers")
        self.assertEqual(p.last["unknown"], 2)

    def test_lost_ack_needs_new_gateway_floor_not_coordinator_zero(self):
        feed, floor, proof = case(2)
        feed.row.update(unknown=3, admitted=9)
        with self.assertRaises(ValueError):
            Phases.from_floor(PID, GEN, feed, floor=floor, reconciled=proof)
        self.assertFalse(quiet(coordinator(unknown=1)))
        self.assertTrue(quiet(coordinator(unknown=0)))
        feed, floor, proof = case(3)
        p = Phases.from_floor(PID, GEN, feed, floor=floor, reconciled=proof)
        self.assertEqual(close(feed, p), "draining")
        feed.row.update(completed=6, active=0, pending=0)
        self.assertEqual(p.step(), "idle")
        self.assertEqual(p.step("headers"), "headers")
        self.assertEqual(p.last["unknown"], 3)

    def test_ongoing_work_never_becomes_idle_by_waiting_or_coordinator_zero(self):
        feed, floor, proof = case(2)
        self.assertFalse(quiet(coordinator(active=1, unknown=1, clients=1, engine_idle=False)))
        p = Phases.from_floor(PID, GEN, feed, floor=floor, reconciled=proof)
        self.assertEqual(close(feed, p), "draining")
        for _ in range(3):
            self.assertEqual(p.step(), "draining")
        self.assertTrue(quiet(coordinator()))
        self.assertEqual(p.step(), "draining")
        with self.assertRaises(ValueError):
            p.step("headers")
        self.assertEqual(p.phase, "failed")

    def test_identical_snapshots_do_not_identify_history(self):
        first = case(2)
        second = case(2)
        p1 = Phases.from_floor(PID, GEN, first[0], floor=first[1], reconciled=first[2])
        p2 = Phases.from_floor(PID, GEN, second[0], floor=second[1], reconciled=second[2])
        self.assertEqual(p1.last, p2.last)
        lost_ack = [coordinator(unknown=1), coordinator()]
        slow_work = [coordinator(active=1, clients=1, engine_idle=False), coordinator()]
        self.assertNotEqual(lost_ack[0], slow_work[0])
        self.assertEqual(lost_ack[-1], slow_work[-1])
        self.assertTrue(quiet(lost_ack[-1]) and quiet(slow_work[-1]))
        self.assertEqual((p1.phase, p2.phase), ("open", "open"))

    def test_gateway_reset_cannot_be_absorbed_by_coordinator_zero(self):
        feed, floor, proof = case(2)
        feed.row.update(unknown=0, admitted=6)
        self.assertTrue(quiet(coordinator()))
        with self.assertRaises(ValueError):
            Phases.from_floor(PID, GEN, feed, floor=floor, reconciled=proof)


if __name__ == "__main__":
    unittest.main()
