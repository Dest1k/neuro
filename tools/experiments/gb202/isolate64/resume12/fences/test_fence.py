import unittest
from dataclasses import fields, replace
from itertools import permutations

from fence import DECIDE, NS, OPEN, TTL, UNDO, Decision, Event, Proof, Scope, State

A = Scope("a", "boot", "digest")
P = State(A, "gen")
HUNG = P.step(Event.NORMAL, A, 80 * NS)
FREE = HUNG.step(Event.ABSENT, A, 81 * NS)


def good(now):
    return Proof(A, "gen", now - 20, now - 1, current=True, time_policy=True,
                 external_fresh=True, unrevoked=True, response=True, services=True,
                 hardware=True, protections=True, miner=True)


def commit(now, state=FREE, **changes):
    return state.step(Event.COMMIT, A, now, replace(good(now), **changes))


class Arbitration(unittest.TestCase):
    def test_normal_release_survives_both_timers(self):
        s = FREE.step(Event.TIMER, A, OPEN)
        self.assertIs(s.decision, Decision.PENDING)
        self.assertFalse(s.needs_open)
        s = commit(DECIDE - 1, s)
        self.assertIs(s.decision, Decision.KEEP)
        self.assertIs(s.step(Event.UNDO, A, UNDO).decision, Decision.KEEP)

    def test_hung_and_absent_normal(self):
        for state in (P, HUNG):
            s = state.step(Event.TIMER, A, OPEN)
            self.assertTrue(s.needs_open)
            self.assertIs(s.decision, Decision.RETURN)
            s = s.step(Event.ABSENT, A, OPEN + 1)
            self.assertFalse(s.needs_open)
            self.assertIs(commit(DECIDE - 1, s).decision, Decision.RETURN)

    def test_readback_deadline_even_if_dispatch_late(self):
        for at, result in ((OPEN - 1, Decision.KEEP), (OPEN, Decision.RETURN),
                           (OPEN + 1, Decision.RETURN)):
            s = HUNG.step(Event.ABSENT, A, at).step(Event.TIMER, A, OPEN + NS)
            self.assertIs(commit(DECIDE - 1, s).decision, result)

    def test_receipt_not_replaced(self):
        s = FREE.step(Event.ABSENT, A, OPEN + NS)
        self.assertEqual(s.opened, FREE.opened)
        with self.assertRaises(ValueError):
            P.step(Event.ABSENT, A, OPEN - 1)
        self.assertTrue(commit(90 * NS, HUNG).needs_open)

    def test_never_wait_for_undo(self):
        for now in (DECIDE, DECIDE + 1, UNDO - 1):
            self.assertIs(commit(now).decision, Decision.RETURN)
        for state in (P, HUNG, FREE):
            s = state.step(Event.UNDO, A, UNDO)
            self.assertIs(s.decision, Decision.RETURN)
            self.assertEqual(s.needs_open, state.opened is None)

    def test_commit_cancel_timer_all_orders(self):
        now = OPEN + NS
        for seq in permutations((Event.CANCEL, Event.COMMIT, Event.TIMER)):
            s = FREE
            for event in seq:
                s = s.step(event, A, now, good(now))
            winner = (Decision.KEEP if seq.index(Event.COMMIT) < seq.index(Event.CANCEL)
                      else Decision.RETURN)
            self.assertIs(s.decision, winner, seq)
            self.assertIs(s.step(Event.UNDO, A, UNDO).decision, winner)

    def test_tied_105_and_176(self):
        for now, events in ((OPEN, (Event.NORMAL, Event.ABSENT, Event.TIMER)),
                            (UNDO, (Event.UNDO, Event.COMMIT, Event.TIMER))):
            for seq in permutations(events):
                s = HUNG if now == OPEN else FREE
                for event in seq:
                    s = s.step(event, A, now, good(now))
                self.assertIs(s.decision, Decision.RETURN, seq)

    def test_status_age_from_start(self):
        now = DECIDE - 1
        self.assertIs(commit(now, started=now - TTL + 1).decision, Decision.KEEP)
        for start in (now - TTL, now - TTL - 1, False, 0.0, now, now - 1):
            self.assertIs(commit(now, started=start).decision, Decision.RETURN)
        self.assertIs(commit(now, observed=now + 1).decision, Decision.RETURN)
        self.assertIs(commit(FREE.opened + 10).decision, Decision.RETURN)

    def test_incomplete_or_stale(self):
        now = OPEN + NS
        for field in fields(Proof):
            if field.type is bool:
                for value in (False, None, 1, "yes"):
                    self.assertIs(commit(now, **{field.name: value}).decision,
                                  Decision.RETURN, field.name)
        self.assertIs(commit(now, generation="old").decision, Decision.RETURN)
        self.assertIs(FREE.step(Event.COMMIT, A, now).decision, Decision.RETURN)

    def test_ambiguous_decision_never_retried(self):
        s = HUNG.step(Event.LOST, A, OPEN - 1)
        self.assertTrue(s.needs_open)
        s = s.step(Event.TIMER, A, OPEN).step(Event.ABSENT, A, OPEN + 1)
        self.assertFalse(s.needs_open)
        s = commit(DECIDE - 1, s).step(Event.CANCEL, A, DECIDE)
        self.assertIs(s.step(Event.UNDO, A, UNDO).decision, Decision.UNKNOWN)

    def test_foreign_attempt_and_time_errors(self):
        for field in fields(A):
            other = replace(A, **{field.name: "foreign"})
            with self.assertRaises(ValueError):
                FREE.step(Event.CANCEL, other, OPEN)
            self.assertIs(commit(OPEN + NS, scope=other).decision, Decision.RETURN)
        for event, now in ((Event.TIMER, OPEN - 1), (Event.UNDO, UNDO - 1),
                           (Event.COMMIT, True), (Event.COMMIT, FREE.now - 1)):
            with self.assertRaises(ValueError):
                FREE.step(event, A, now)
