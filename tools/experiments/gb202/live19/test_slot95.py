"""Synthetic CPU checks for the existing control marker and a two-RID ControlSlot."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from control_slot import ControlSlot
from gateway_admission3 import Admission
from slot95 import Slot95Marker

BOOT = b"synthetic-boot"
GENERATION = "a" * 32
LOCAL = ("synthetic", 8080)
PEER = ("synthetic", 12345)
LEASE = (10, 4_000_000_000)
STAMP = 100
DIGEST = "d" * 64
RIDS = ("0" * 31 + "1", "0" * 31 + "2")


def control_record(rid, *, stamp=STAMP, digest=DIGEST, boot=BOOT,
                   generation=GENERATION, revision=7, interval=LEASE,
                   local=LOCAL, peer=PEER, size=64):
    prefix = b"live19 %s %s %d %d %d %s %d %d %s %d " % (
        boot, generation.encode("ascii"), revision, interval[0], interval[1],
        local[0].encode("ascii"), local[1], peer[1], rid.encode("ascii"), size)
    return prefix + str(stamp).encode("ascii") + b" " + digest.encode("ascii") + b"\n"


class Clock:
    def __init__(self):
        self.now = STAMP + 1
        self.values = []

    def __call__(self):
        return self.values.pop(0) if self.values else self.now


class Fixture:
    def __init__(self):
        self.plan = [
            dict(rid=RIDS[0], body_sha256="b" * 64, prompt_tokens=100,
                 completion_tokens=10, assignment_match=True, answer_correct=True),
            dict(rid=RIDS[1], body_sha256="c" * 64, prompt_tokens=101,
                 completion_tokens=11, assignment_match=True, answer_correct=True),
        ]
        self.original = [[*entry.items()] for entry in self.plan]
        self.admission = Admission()
        self.slot = ControlSlot()
        self.clock = Clock()
        self.interval = list(LEASE)
        self.raw = control_record(RIDS[0])
        self.reads = 0
        self.marker = Slot95Marker(
            self.plan, boot_id=BOOT, gateway_generation=GENERATION,
            read=self.read, clock=self.clock,
            maintenance_interval=lambda: self.interval)

    def read(self):
        self.reads += 1
        return self.raw

    def admit(self, rid, *, raw=None, revision=7, local=LOCAL, peer=PEER,
              size=64, controlled=None, generation=True, initial_body=b"",
              expectations=None):
        self.raw = control_record(rid) if raw is None else raw
        match = self.marker.bind(
            local=local, peer=peer, ids=[rid.encode("ascii")], size=size,
            controlled=[b"live19"] if controlled is None else controlled,
            generation=generation, initial_body=initial_body,
            expectations=[b"100-continue"] if expectations is None else expectations)
        return self.slot.decide(
            self.admission, lambda: (list(LEASE), b"503"), pending=0,
            match=lambda interval, _rev: match(interval, revision))

    def times(self, *values):
        self.clock.values.extend(values)


class Slot95Tests(unittest.TestCase):
    def test_two_sequential_rids_keep_plan_and_first_deadline(self):
        fixture = Fixture()
        fixture.plan[0]["body_sha256"] = "0" * 64
        fixture.plan.reverse()
        fixture.times(101, 102, 103)
        first, refusal = fixture.admit(RIDS[0])
        self.assertIsNone(refusal)
        first_deadline = fixture.slot.spent_until
        first_marker = fixture.slot.marker
        fixture.admission.finish(first, True)
        fixture.times(201, 202, 203)
        second, refusal = fixture.admit(RIDS[1])
        self.assertIsNone(refusal)
        self.assertIsNot(first, second)
        self.assertEqual(fixture.slot.marker, first_marker)
        self.assertEqual(fixture.slot.spent_until, first_deadline)
        self.assertEqual(set(fixture.slot.spent), {rid.encode("ascii") for rid in RIDS})
        self.assertEqual(first_marker[2], tuple(tuple(entry) for entry in fixture.original))
        self.assertEqual(fixture.reads, 2)
        fixture.admission.finish(second, True)
        self.assertEqual((fixture.admission.admitted, fixture.admission.completed), (2, 2))

    def test_duplicate_foreign_and_reused_rids_are_refused(self):
        fixture = Fixture()
        self.assertEqual(fixture.admit("f" * 32), (None, b"503"))
        token, refusal = fixture.admit(RIDS[0])
        self.assertIsNone(refusal)
        self.assertEqual(fixture.admit(RIDS[0]), (None, b"503"))
        self.assertEqual(fixture.admit("f" * 32), (None, b"503"))
        fixture.admission.finish(token, True)
        self.assertEqual(fixture.admit(RIDS[0]), (None, b"503"))
        self.assertEqual(len(fixture.slot.spent), 1)

    def test_marker_change_cannot_extend_or_replace_the_first_binding(self):
        for raw in (control_record(RIDS[1], stamp=STAMP + 1),
                    control_record(RIDS[1], digest="e" * 64)):
            with self.subTest(raw=raw[-80:]):
                fixture = Fixture()
                token, refusal = fixture.admit(RIDS[0])
                self.assertIsNone(refusal)
                fixture.admission.finish(token, True)
                deadline = fixture.slot.spent_until
                self.assertEqual(fixture.admit(RIDS[1], raw=raw), (None, b"503"))
                self.assertEqual(fixture.slot.spent_until, deadline)
                self.assertTrue(fixture.slot.failed)
                self.assertEqual(fixture.admit(RIDS[1]), (None, b"503"))
                self.assertEqual(len(fixture.slot.spent), 1)

    def test_every_control_needs_a_fresh_unexpired_record(self):
        cases = (
            ("expired", STAMP, (101, 102, STAMP + 3_000_000_000)),
            ("future", STAMP + 2, (100, 101, 102)),
            ("before_window", LEASE[0] - 1, (101, 102, 103)),
            ("beyond_window", LEASE[1] - 3_000_000_000,
             (LEASE[1] - 3_000_000_000 + 1, LEASE[1] - 3_000_000_000 + 2,
              LEASE[1] - 3_000_000_000 + 3)),
        )
        for name, stamp, times in cases:
            with self.subTest(name=name):
                fixture = Fixture()
                fixture.times(*times)
                self.assertEqual(
                    fixture.admit(RIDS[0], raw=control_record(RIDS[0], stamp=stamp)),
                    (None, b"503"))
        fixture = Fixture()
        token, refusal = fixture.admit(RIDS[0])
        self.assertIsNone(refusal)
        fixture.admission.finish(token, True)
        fixture.times(*([STAMP + 3_000_000_000] * 3))
        self.assertEqual(fixture.admit(RIDS[1]), (None, b"503"))
        self.assertEqual(fixture.reads, 2)

    def test_nonmonotonic_read_or_use_is_rejected(self):
        for times in ((102, 101, 102), (100, 102, 101)):
            with self.subTest(times=times):
                fixture = Fixture()
                fixture.times(*times)
                self.assertEqual(fixture.admit(RIDS[0]), (None, b"503"))
                self.assertEqual(fixture.slot.spent, {})

    def test_existing_request_and_interval_binding_is_preserved(self):
        changes = (
            dict(peer=("other", 12345)), dict(size=0), dict(size=65537),
            dict(controlled=[b"other"]), dict(generation=False),
            dict(initial_body=b"x"), dict(expectations=[]), dict(revision=8),
        )
        for change in changes:
            with self.subTest(change=change):
                fixture = Fixture()
                self.assertEqual(fixture.admit(RIDS[0], **change), (None, b"503"))
                self.assertEqual(fixture.slot.spent, {})
        fixture = Fixture()
        fixture.interval = [LEASE[0] + 1, LEASE[1]]
        self.assertEqual(fixture.admit(RIDS[0]), (None, b"503"))

    def test_malformed_or_changed_record_is_rejected(self):
        records = (
            b"", b"not-a-control",
            control_record(RIDS[0], boot=b"other-boot"),
            control_record(RIDS[0], generation="b" * 32),
            control_record(RIDS[0], revision=8),
            control_record(RIDS[0], interval=(11, LEASE[1])),
            control_record(RIDS[0], local=("other", 8080)),
            control_record(RIDS[0], peer=("synthetic", 54321)),
            control_record(RIDS[0], size=65),
            control_record(RIDS[0])[:-1] + b"0\n",
            control_record(RIDS[0], stamp=0),
        )
        for raw in records:
            with self.subTest(raw=raw[:60]):
                fixture = Fixture()
                self.assertEqual(fixture.admit(RIDS[0], raw=raw), (None, b"503"))
                self.assertEqual(fixture.slot.spent, {})


if __name__ == "__main__":
    unittest.main()
