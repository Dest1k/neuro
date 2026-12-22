"""Synthetic cohort delivery permutations. No ControlSlot, network, site or GPU."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from control_witness import CohortWitness
from gateway_admission3 import Admission
from phases import Phases
from test_account68 import Feed

PID, GEN = 42, "a" * 32


def make_plan(size):
    return [dict(rid=f"{i + 1:032x}",
                 body_sha256=sha256(f"body-{i}".encode()).hexdigest(),
                 prompt_tokens=100 + i, completion_tokens=10 + i,
                 assignment_match=True, answer_correct=True)
            for i in range(size)]


def registry_request(registry):
    token = object()
    registry.live.add(token)
    registry.admitted += 1
    return token


def report(entry, **changes):
    base = 1000 + int(entry["rid"], 16) * 10
    result = dict(entry, ok=True, digest_match=True, error_free=True,
                  http_status=200, body_ns=base, headers_ns=base + 1,
                  content_first_ns=base + 2, done_ns=base + 3,
                  eof_ns=base + 4, finish_ns=base + 5)
    result.update(changes)
    return result


class Fixture:
    def __init__(self, size, *, plan=None):
        self.adm = Admission()
        self.adm.admitted, self.adm.completed, self.adm.unknown = 7, 5, 2
        self.lease = 10, 1_000_000_000
        self.ns = 11
        self.plan = make_plan(size) if plan is None else plan
        self.trace = CohortWitness(PID, GEN, self.lease, *self.read(), plan=self.plan)
        self.tokens = {}
        self.start()

    def read(self):
        self.ns += 5
        row = self.adm.snapshot(list(self.lease), 0)
        row.update(at=self.ns, pid=PID, generation=GEN)
        return row, self.ns - 1, self.ns + 1

    def start(self):
        assert self.trace.observe(*self.read(), event="headers") == "headers"

    def observe(self, event=None, proof=None):
        return self.trace.observe(*self.read(), event=event, proof=proof)

    def admit(self, rid):
        self.tokens[rid] = registry_request(self.adm)

    def body(self, rid, hold=True):
        return self.observe("body", {"rid": rid, "hold": hold})

    def finish(self, rid):
        self.adm.finish(self.tokens[rid], True)
        return self.observe()

    def client(self, current_rid, **changes):
        entry = next(row for row in self.plan if row["rid"] == current_rid)
        return self.observe("delivered", report(entry, **changes))

    def settle(self):
        return self.observe("settled", True)


class Cohort80(unittest.TestCase):
    def test_sequential_sizes_one_through_eight(self):
        for size in range(1, 9):
            with self.subTest(size=size):
                fixture = Fixture(size)
                for entry in fixture.plan:
                    rid = entry["rid"]
                    fixture.admit(rid)
                    self.assertIn(fixture.body(rid), ("body", "finishing"))
                    fixture.finish(rid)
                    fixture.client(rid)
                self.assertEqual(fixture.trace.phase, "delivered")
                self.assertEqual(fixture.settle(), "settled")
                self.assertEqual(fixture.observe(), "settled")

    def test_overlapped_reverse_and_split_gateway_order(self):
        for size in range(1, 9):
            with self.subTest(size=size):
                fixture = Fixture(size)
                for entry in fixture.plan:
                    fixture.admit(entry["rid"])
                for entry in reversed(fixture.plan):
                    fixture.body(entry["rid"])
                for entry in fixture.plan[::2]:
                    fixture.finish(entry["rid"])
                for entry in reversed(fixture.plan):
                    fixture.client(entry["rid"])
                for entry in fixture.plan[1::2]:
                    fixture.finish(entry["rid"])
                self.assertEqual(fixture.trace.phase, "delivered")
                self.assertEqual(fixture.settle(), "settled")

    def test_duplicate_foreign_and_unheld_body_are_terminal(self):
        for mode in ("duplicate", "foreign", "unheld", "unadmitted"):
            with self.subTest(mode=mode):
                fixture = Fixture(1)
                rid = fixture.plan[0]["rid"]
                if mode != "unadmitted":
                    fixture.admit(rid)
                if mode == "duplicate":
                    fixture.body(rid)
                with self.assertRaises(ValueError):
                    fixture.body("f" * 32 if mode == "foreign" else rid,
                                 hold=mode != "unheld")
                with self.assertRaises(ValueError):
                    fixture.observe()

    def test_wrong_plan_binding_or_error_result_is_rejected(self):
        cases = (dict(prompt_tokens=101), dict(completion_tokens=999),
                 dict(rid="f" * 32), dict(body_sha256="0" * 64),
                 dict(assignment_match=False),
                 dict(answer_correct=False), dict(ok=False), dict(digest_match=False),
                 dict(error_free=False), dict(http_status=503), dict(finish_ns=1))
        for changes in cases:
            with self.subTest(changes=changes):
                fixture = Fixture(1)
                rid = fixture.plan[0]["rid"]
                fixture.admit(rid)
                fixture.body(rid)
                with self.assertRaises(ValueError):
                    fixture.client(rid, **changes)
                self.assertEqual(fixture.trace.phase, "failed")

    def test_repeated_client_and_missing_client_cannot_settle(self):
        fixture = Fixture(2)
        for entry in fixture.plan:
            fixture.admit(entry["rid"])
            fixture.body(entry["rid"])
            fixture.finish(entry["rid"])
        first = fixture.plan[0]["rid"]
        fixture.client(first)
        with self.assertRaises(ValueError):
            fixture.client(first)
        fixture = Fixture(2)
        for entry in fixture.plan:
            fixture.admit(entry["rid"])
            fixture.body(entry["rid"])
            fixture.finish(entry["rid"])
        fixture.client(first)
        with self.assertRaises(ValueError):
            fixture.settle()

    def test_unknown_change_and_extra_work_block_settled(self):
        for mode in ("unknown", "extra"):
            with self.subTest(mode=mode):
                fixture = Fixture(1)
                rid = fixture.plan[0]["rid"]
                fixture.admit(rid)
                fixture.body(rid)
                fixture.finish(rid)
                fixture.client(rid)
                if mode == "unknown":
                    fixture.adm.unknown += 1
                    fixture.adm.completed -= 1
                else:
                    fixture.admit("extra")
                with self.assertRaises(ValueError):
                    fixture.settle()

    def test_plan_size_is_bounded(self):
        for size in (0, 9):
            with self.subTest(size=size), self.assertRaises(ValueError):
                Fixture(size)
        duplicate = make_plan(2)
        duplicate[1]["rid"] = duplicate[0]["rid"]
        with self.assertRaises(ValueError):
            Fixture(2, plan=duplicate)

    def test_phases_accepts_optional_cohort_plan(self):
        feed = Feed()
        base = feed.baseline()
        plan = make_plan(2)
        phases = Phases.from_floor(PID, GEN, feed, **base, cohort_plan=plan)
        self.assertEqual(feed.close(phases), "idle")
        self.assertEqual(phases.step("headers"), "headers")
        for entry in plan:
            rid = entry["rid"]
            token = registry_request(feed.admission)
            self.assertIn(phases.step("body", {"rid": rid, "hold": True}),
                          ("body", "finishing"))
            feed.admission.finish(token, True)
            self.assertIn(phases.step("delivered", report(entry)),
                          ("finishing", "delivered"))
        self.assertEqual(phases.phase, "delivered")
        self.assertEqual(phases.step("settled", True), "settled")


if __name__ == "__main__":
    unittest.main()
