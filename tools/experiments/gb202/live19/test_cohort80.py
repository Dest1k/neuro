"""CPU-only delivery permutations and ControlSlot integration with simulated clocks."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from cohort_overlap import cohort_overlap
from control_slot import ControlSlot
from window_budget import ARCHIVE
from control_witness import CohortPlan, CohortWitness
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


def report(entry, base, **changes):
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
        plan = make_plan(size) if plan is None else plan
        self.plan = list(plan.entries.values()) if type(plan) is CohortPlan else plan
        self.trace = CohortWitness(PID, GEN, self.lease, *self.read(), max_lease_ns=ARCHIVE.max_lease_ns, plan=plan)
        self.tokens = {}
        self.sent = {}
        self.observe("headers")

    def read(self):
        self.ns += 20
        row = self.adm.snapshot(list(self.lease), 0)
        row.update(at=self.ns, pid=PID, generation=GEN)
        return row, self.ns - 1, self.ns + 1

    def observe(self, event=None, proof=None):
        return self.trace.observe(*self.read(), event=event, proof=proof)

    def admit(self, rid):
        self.tokens[rid] = registry_request(self.adm)

    def body(self, rid, hold=True):
        phase = self.observe("body", {"rid": rid, "hold": hold})
        self.sent[rid] = self.ns + 2
        return phase

    def finish(self, rid):
        self.adm.finish(self.tokens[rid], True)
        return self.observe()

    def client(self, current_rid, **changes):
        entry = next(row for row in self.plan if row["rid"] == current_rid)
        return self.observe("delivered", report(entry, self.sent[current_rid], **changes))

    def settle(self):
        return self.observe("settled", True)


class Cohort80(unittest.TestCase):
    def test_isolated_pair_body_allowance(self):
        for reverse in (False, True):
            for first_delivery in ("client", "gateway"):
                with self.subTest(reverse=reverse, first_delivery=first_delivery):
                    plan = CohortPlan(make_plan(2))
                    f = Fixture(2, plan=plan)
                    a, b = sorted(plan.entries, reverse=reverse)
                    f.admit(a)
                    f.admit(b)
                    f.observe()
                    bound = f.trace.pair_outstanding
                    self.assertEqual(bound(plan, a), 0)
                    self.assertEqual(bound(plan, b), 0)
                    f.body(a)
                    self.assertEqual(bound(plan, b), 1)
                    with self.assertRaises(ValueError):
                        bound(plan, a)
                    with self.assertRaises(ValueError):
                        bound(CohortPlan(make_plan(2)), b)
                    with self.assertRaises(ValueError):
                        bound(plan, "0" * 32)
                    if first_delivery == "client":
                        f.client(a)
                        self.assertEqual(bound(plan, b), 0)
                        f.finish(a)
                    else:
                        f.finish(a)
                        self.assertEqual(bound(plan, b), 0)
                        f.client(a)
                    self.assertEqual(bound(plan, b), 0)
                    f.body(b)
                    f.finish(b)
                    f.client(b)
                    self.assertEqual(f.settle(), "settled")

    def test_pair_allowance_never_replaces_delivery_or_extends_to_larger_groups(self):
        for size in (2, 3):
            plan = CohortPlan(make_plan(size))
            f = Fixture(size, plan=plan)
            a, b, *_ = plan.entries
            f.admit(a)
            f.admit(b)
            f.body(a)
            if size == 2:
                self.assertEqual(f.trace.pair_outstanding(plan, b), 1)
                f.adm.finish(f.tokens[a], False)
                with self.assertRaises(ValueError):
                    f.body(b)
            with self.assertRaises(ValueError):
                f.trace.pair_outstanding(plan, b)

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
                 dict(error_free=False), dict(http_status=503), dict(finish_ns=1),
                 dict(body_ns=1), dict(finish_ns=100_000), dict(rid=[]))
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

    def test_bad_plan_fails_while_open(self):
        for plan in ([], make_plan(9), [dict(make_plan(1)[0], completion_tokens=0)]):
            feed = Feed()
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                Phases.from_floor(PID, GEN, feed, window=ARCHIVE, **feed.baseline(), cohort_plan=plan)
            self.assertIsNone(feed.interval)

    def test_no_admission_before_headers(self):
        feed = Feed()
        phases = Phases.from_floor(PID, GEN, feed, window=ARCHIVE, **feed.baseline(), cohort_plan=make_plan(2))
        self.assertEqual(feed.close(phases), "idle")
        registry_request(feed.admission)
        with self.assertRaises(ValueError):
            phases.step()
        self.assertEqual(phases.phase, "failed")

    def test_no_completion_before_body_release(self):
        for event in (None, "body"):
            fixture = Fixture(2)
            rid = fixture.plan[0]["rid"]
            fixture.admit(rid)
            fixture.adm.finish(fixture.tokens[rid], True)
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    fixture.observe(event, {"rid": rid, "hold": True} if event else None)
                self.assertEqual(fixture.trace.phase, "failed")

    def test_completed_http_refusal_cannot_count_as_success(self):
        fixture = Fixture(2)
        first, second = [entry["rid"] for entry in fixture.plan]
        for rid in (first, second):
            fixture.admit(rid)
            fixture.body(rid)
            fixture.finish(rid)
        fixture.client(first)
        self.assertEqual(fixture.trace.delta, (2, 2))
        with self.assertRaises(ValueError):
            fixture.client(second, http_status=429)
        self.assertEqual(fixture.trace.phase, "failed")

    def test_control_slot_with_phases(self):
        for size in range(1, 9):
            for overlap in (False, True):
                with self.subTest(size=size, overlap=overlap):
                    self.run_group(make_plan(size), overlap)

    def run_group(self, plan, overlap, *, confirm=None, on_settled=None, reporter=report):
        feed, slot = Feed(), ControlSlot()
        prepared = feed()
        original = [dict(entry) for entry in plan]
        phases = Phases(PID, GEN, feed, window=ARCHIVE, prepared=prepared, cohort_plan=original)
        original[0]["rid"] = "f" * 32
        self.assertEqual(feed.close(phases), "idle")
        idle = phases.isolated
        evidence = PID, GEN, idle["at"], idle["unknown"]
        self.assertEqual(phases.step("headers", evidence), "headers")
        marker = tuple((e["rid"], e["body_sha256"]) for e in plan)

        def decision():
            return feed.interval, b"503"

        def admit(entry):
            identity = entry["rid"], entry["body_sha256"]

            def match(interval, revision):
                if interval == feed.interval and revision == idle["revision"] and identity in marker:
                    return marker, identity[0].encode("ascii")
                return None

            return slot.decide(feed.admission, decision, pending=feed.pending, match=match)

        self.assertEqual(admit(dict(plan[0], body_sha256="0" * 64)), (None, b"503"))
        reports = []
        for batch in ([plan] if overlap else [[e] for e in plan]):
            bodies = []
            for entry in batch:
                token, refusal = admit(entry)
                self.assertIsNone(refusal)
                self.assertIs(token, slot.spent[entry["rid"].encode("ascii")])
                self.assertEqual(admit(entry), (None, b"503"))
                self.assertEqual(feed.admission.decide(decision), (None, b"503"))
                # The client associated with this admitted RID gets the interim response.
                held = True if confirm is None else confirm(entry["rid"])
                phases.step("body", {"rid": entry["rid"], "hold": held})
                bodies.append((token, entry, phases.end))
            # All body marks of this batch are known before any report is built.
            common = max(end for _, _, end in bodies) + 1
            clients = []
            for token, entry, end in bodies:
                proof = reporter(entry, common if overlap else end + 1)
                reports.append(proof)
                clients.append((token, proof))
            for index, (token, proof) in enumerate(reversed(clients)):
                if index % 2:
                    feed.admission.finish(token, True)
                    phases.step("delivered", proof)
                else:
                    phases.step("delivered", proof)
                    feed.admission.finish(token, True)
                    phases.step()
        self.assertEqual(phases.phase, "delivered")
        summary = cohort_overlap(plan, reports)
        if overlap and len(plan) >= 2:
            self.assertEqual(summary["peak"], len(plan))
            self.assertGreater(summary["overlap_ns"], 0)
        else:
            self.assertEqual(summary["peak"], 1)
            self.assertEqual(summary["overlap_ns"], 0)
        self.assertEqual(phases.step("settled", True), "settled")
        self.assertEqual(phases.last["completed"], len(plan))
        if on_settled is not None:
            on_settled(phases)
        feed.interval = None
        self.assertEqual(phases.step("opened"), "opened")


if __name__ == "__main__":
    unittest.main()
