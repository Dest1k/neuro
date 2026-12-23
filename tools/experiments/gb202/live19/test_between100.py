"""Synthetic two-client boundary using the real Phases, CohortWitness and ControlSlot."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from between100 import between100
from control_slot import ControlSlot
from control_witness import CohortPlan
from phases import Phases
from test_account68 import Feed, GEN, PID
from test_cohort80 import report

RIDS = ("1" * 32, "2" * 32)


class Fixture:
    def __init__(self):
        self.plan = [
            dict(rid=RIDS[0], body_sha256="b" * 64, prompt_tokens=371,
                 completion_tokens=192, assignment_match=True, answer_correct=True),
            dict(rid=RIDS[1], body_sha256="c" * 64, prompt_tokens=371,
                 completion_tokens=192, assignment_match=True, answer_correct=True),
        ]
        self.frozen = CohortPlan(self.plan)
        self.feed = Feed()
        self.admission = self.feed.admission
        self.slot = ControlSlot()
        self.phases = Phases(PID, GEN, self.feed, prepared=self.feed(),
                             cohort_plan=self.plan)
        self.idle_phase = self.feed.close(self.phases)
        idle = self.phases.isolated
        self.phases.step("headers", (PID, GEN, idle["at"], idle["unknown"]))
        self.revision = idle["revision"]
        self.tokens = {}

    def admit(self, position):
        rid = RIDS[position]
        binding = (self.feed.interval, self.feed.interval[0] + 3_000_000_000,
                   self.plan[position]["body_sha256"].encode("ascii"), rid.encode("ascii"))

        def match(interval, revision):
            if interval == self.feed.interval and revision == self.revision:
                return self.slot.serial_match(
                    self.admission, interval, self.frozen, rid.encode("ascii"), binding)

        token, refusal = self.slot.decide(
            self.admission, lambda: (self.feed.interval, b"503"),
            pending=self.feed.pending, match=match)
        if refusal is None:
            self.tokens[position] = token
        return token, refusal

    def first_body(self):
        token, refusal = self.admit(0)
        if refusal is not None:
            raise AssertionError("first control refused")
        self.phases.step("body", {"rid": RIDS[0], "hold": True})
        return token

    def report(self, position):
        return self.phases.step(
            "delivered", report(self.plan[position], self.phases.end + 1))

    def finish(self, position, complete=True):
        self.admission.finish(self.tokens[position], complete)

    def allowed(self, *, exited=True, compute_halted=True):
        return between100(self.phases, self.slot, self.admission,
                          self.feed.interval, self.feed.pending,
                          first_exited=exited, compute_halted=compute_halted)

    def second_body(self):
        token, refusal = self.admit(1)
        if refusal is not None:
            raise AssertionError("second control refused")
        self.phases.step("body", {"rid": RIDS[1], "hold": True})
        return token

    def settle(self):
        self.report(1)
        if self.phases.phase != "delivered":
            raise AssertionError("group not delivered")
        return self.phases.step("settled", True)


class Between100Tests(unittest.TestCase):
    def test_registry_completion_before_report_allows_second_headers(self):
        fixture = Fixture()
        self.assertEqual(fixture.idle_phase, "idle")
        fixture.first_body()
        fixture.finish(0)
        self.assertTrue(fixture.allowed())
        self.assertEqual(fixture.phases.phase, "body")
        self.assertNotEqual(fixture.phases.phase, "delivered")
        fixture.second_body()
        fixture.report(0)
        fixture.finish(1)
        self.assertEqual(fixture.settle(), "settled")
        self.assertFalse(fixture.allowed())

    def test_report_before_registry_completion_waits_for_live_ticket(self):
        fixture = Fixture()
        fixture.first_body()
        self.assertEqual(fixture.report(0), "finishing")
        self.assertFalse(fixture.allowed())
        self.assertEqual(fixture.admit(1), (None, b"503"))
        fixture.finish(0)
        self.assertTrue(fixture.allowed())
        self.assertEqual(fixture.phases.phase, "finishing")
        fixture.second_body()
        fixture.finish(1)
        self.assertEqual(fixture.settle(), "settled")

    def test_ordinary_refusals_and_early_second_do_not_fail_group(self):
        fixture = Fixture()
        fixture.first_body()
        fixture.report(0)
        self.assertEqual(
            fixture.admission.decide(lambda: (fixture.feed.interval, b"503")),
            (None, b"503"))
        self.assertEqual(fixture.admit(1), (None, b"503"))
        self.assertFalse(fixture.allowed())
        fixture.finish(0)
        self.assertEqual(
            fixture.admission.decide(lambda: (fixture.feed.interval, b"503")),
            (None, b"503"))
        self.assertTrue(fixture.allowed())
        self.assertEqual(fixture.admission.refused, 3)
        self.assertFalse(fixture.slot.failed)
        self.assertEqual(fixture.phases.phase, "finishing")
        fixture.second_body()
        fixture.finish(1)
        self.assertEqual(fixture.settle(), "settled")

    def test_exit_and_zero_compute_are_explicit_prerequisites(self):
        for exited, halted in ((False, True), (True, False), (False, False)):
            with self.subTest(exited=exited, halted=halted):
                fixture = Fixture()
                fixture.first_body()
                fixture.finish(0)
                at = fixture.feed.at
                self.assertFalse(fixture.allowed(exited=exited, compute_halted=halted))
                self.assertEqual(fixture.feed.at, at)
                self.assertEqual(len(fixture.slot.spent), 1)

    def test_unknown_pending_and_foreign_work_cannot_open_boundary(self):
        for mode in ("unknown", "pending", "foreign"):
            with self.subTest(mode=mode):
                fixture = Fixture()
                fixture.first_body()
                fixture.finish(0, complete=mode != "unknown")
                if mode == "pending":
                    fixture.feed.pending = 1
                elif mode == "foreign":
                    fixture.admission.live.add(object())
                    fixture.admission.admitted += 1
                if mode in ("unknown", "pending"):
                    with self.assertRaises(ValueError):
                        fixture.allowed()
                else:
                    self.assertFalse(fixture.allowed())
                self.assertEqual(fixture.admit(1), (None, b"503"))

    def test_failed_control_never_admits_second(self):
        fixture = Fixture()
        fixture.first_body()
        fixture.finish(0)
        fixture.slot.failed = True
        self.assertFalse(fixture.allowed())
        self.assertEqual(fixture.admit(1), (None, b"503"))


if __name__ == "__main__":
    unittest.main()
