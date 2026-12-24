"""Event-loop admission and serialized observer checks, with synthetic counts."""

from pathlib import Path
import copy
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from control_slot import ControlSlot
from window_budget import ARCHIVE
from control_witness import CohortPlan, ControlWitness
from gateway_admission3 import Admission


OK = dict(ok=True, digest_match=True, error_free=True, http_status=200,
          prompt_tokens=371, completion_tokens=64, body_ns=1, headers_ns=2,
          content_first_ns=3, done_ns=4, eof_ns=5, finish_ns=6)


class Trial(unittest.TestCase):
    def setUp(self):
        self.adm = Admission()
        self.slot = ControlSlot()
        self.lease = 10, 1000000000
        self.ns = 11
        self.adm.admitted, self.adm.completed, self.adm.unknown = 7, 5, 2
        self.trace = ControlWitness(42, "a"*32, self.lease, *self.read(), max_lease_ns=ARCHIVE.max_lease_ns)

    def read(self):
        self.ns += 5
        row = self.adm.snapshot(list(self.lease), 0)
        row.update(at=self.ns, pid=42, generation="a"*32)
        return row, self.ns-1, self.ns+1

    def request(self, match=True, pending=0):
        return self.slot.decide(self.adm, lambda: (list(self.lease), b"503"),
                                pending=pending, match=lambda *args: match)

    def test_serial_order_delivery_and_per_request_bindings(self):
        source = [dict(rid=str(i)*32, body_sha256=digest*64, prompt_tokens=371,
                       completion_tokens=192, assignment_match=True, answer_correct=True)
                  for i, digest in enumerate("bc")]
        plan = CohortPlan(source)
        first, second = (key.encode("ascii") for key in plan.entries)
        interval = [10, 10_000_000_000]
        a = (interval, 3_000_000_010, b"b"*64, b"first")
        early = (interval, a[1], b"c"*64, b"early")
        b = (interval, 7_000_000_010, b"c"*64, b"second")

        def admit(rid, binding, stamp, *, pending=0, frozen=plan):
            def match(window, revision):
                # The existing reader checks the per-request deadline and identity.
                if binding is not None and stamp < binding[1]:
                    return self.slot.serial_match(self.adm, window, frozen, rid, binding)
            return self.slot.decide(self.adm, lambda: (interval, b"503"),
                                    pending=pending, match=match)

        rejected = None, b"503"
        self.assertEqual(admit(second, early, 11), rejected)
        self.assertEqual(admit(first, None, 11), rejected)
        self.assertEqual(admit(first, early, 11), rejected)
        self.assertFalse(self.slot.spent)
        token, refusal = admit(first, a, 11)
        self.assertIsNone(refusal)
        self.assertEqual(admit(second, early, 12), rejected)
        self.adm.finish(token, True)
        self.assertEqual(admit(first, a, 12), rejected)
        self.assertEqual(admit(second, a, 12), rejected)
        self.assertEqual(admit(second, early, early[1]), rejected)
        self.assertEqual(admit(second, b, b[1]-1, pending=1), rejected)
        source.reverse()
        token, refusal = admit(second, b, b[1]-1)
        self.assertIsNone(refusal)
        self.adm.finish(token, True)
        self.assertEqual(list(self.slot.spent), [first, second])
        self.assertEqual(admit(second, b, b[1]-1), rejected)
        self.assertEqual((self.adm.admitted, self.adm.completed, self.adm.unknown), (9, 7, 2))

        # A new window can start at position zero, but its plan may not
        # change once the first control has consumed its position.
        interval = [10_000_000_000, 20_000_000_000]
        a = (interval, interval[0]+30, b"b"*64, b"first")
        b = (interval, interval[0]+40, b"c"*64, b"second")
        token, refusal = admit(first, a, interval[0]+1)
        self.assertIsNone(refusal)
        self.adm.finish(token, True)
        source.reverse()
        source[0]["completion_tokens"] += 1
        self.assertEqual(admit(second, b, interval[0]+2, frozen=CohortPlan(source)), rejected)
        self.assertTrue(self.slot.failed)

    def verify(self, event=None, proof=True):
        return self.trace.observe(*self.read(), event=event, proof=proof)

    def start(self):
        self.verify("headers")
        token, refusal = self.request()
        self.assertIsNone(refusal)
        self.assertEqual(self.verify("body"), "body")
        return token

    def test_one_fixed_set_including_overlapping_delivery(self):
        marker = b"bound group"
        live = []
        for i in range(8):
            key = marker, bytes([i])
            token, error = self.request(key)
            self.assertIsNone(error)
            self.assertEqual(self.request(key), (None, b"503"))
            if i % 2:
                self.adm.finish(token, True)
                self.assertEqual(self.request(key), (None, b"503"))
            else:
                live.append(token)
        self.assertEqual(self.request((marker, b"extra")), (None, b"503"))
        for token in reversed(live):
            self.adm.finish(token, True)
        row = self.read()[0]
        self.assertEqual((row["admitted"], row["completed"], row["active"], row["unknown"]),
                         (15, 13, 0, 2))

    def test_marker_change_latches_and_failed_delivery_blocks_next(self):
        token, _ = self.request((b"set", b"first"))
        self.adm.finish(token, True)
        self.assertEqual(self.request((b"changed", b"next")), (None, b"503"))
        self.assertEqual(self.request((b"set", b"next")), (None, b"503"))
        self.lease = 2000000000, 3000000000
        token, _ = self.request((b"fresh", b"first"))
        self.adm.finish(token, False)
        self.assertEqual(self.request((b"fresh", b"next")), (None, b"503"))

    def test_only_live_members_of_the_current_set(self):
        token, _ = self.request((b"set", b"first"))
        self.assertEqual(self.request((b"set", b"next"), pending=1), (None, b"503"))
        self.adm.live.remove(token)
        self.adm.live.add(object())
        self.assertEqual(self.request((b"set", b"next")), (None, b"503"))

    def test_delivery_before_settled(self):
        for match, pending in ((False, 0), (1, 0), (True, 1)):
            self.assertEqual(self.request(match, pending), (None, b"503"))
        token = self.start()
        self.assertEqual(self.request(), (None, b"503"))
        self.assertEqual(self.verify(), "body")
        self.adm.finish(token, True)
        self.assertEqual(self.verify(), "body")
        self.assertEqual(self.verify("delivered", OK), "delivered")
        self.assertEqual(self.request(), (None, b"503"))
        self.assertEqual(self.verify("settled"), "settled")
        self.assertEqual(self.adm.refused, 5)
        self.assertEqual(self.adm.unknown, 2)

    def test_complete_transport_is_not_success(self):
        self.adm.finish(self.start(), True)
        for override in (dict(http_status=503), dict(error_free=False), dict(ok=False),
                         dict(prompt_tokens=64), dict(completion_tokens=0),
                         dict(digest_match=False), dict(done_ns=0), dict(eof_ns=None),
                         dict(finish_ns=4), dict(content_first_ns=2)):
            with self.subTest(case=override):
                witness = copy.copy(self.trace)
                with self.assertRaises(ValueError):
                    witness.observe(*self.read(), event="delivered", proof=OK | override)
                self.assertEqual(witness.phase, "failed")
        self.verify("delivered", OK)
        with self.assertRaises(ValueError):
            self.verify("settled", False)

    def test_no_body_without_hold(self):
        self.verify("headers")
        self.request()
        with self.assertRaises(ValueError):
            self.verify("body", False)

    def test_reopening_does_not_restore_spent_slot(self):
        self.adm.finish(self.start(), True)
        self.adm.observe(None)
        self.assertEqual(self.request(), (None, b"503"))
        self.lease = 20, 1000000001
        self.assertEqual(self.request(), (None, b"503"))
        self.lease = 2000000000, 3000000000
        token, refusal = self.request()
        self.assertIsNone(refusal)
        self.adm.finish(token, True)

    def test_abort_uses_slot_and_latches_witness(self):
        self.adm.finish(self.start(), False)
        self.assertEqual(self.request(), (None, b"503"))
        with self.assertRaises(ValueError):
            self.verify()
        with self.assertRaises(ValueError):
            self.verify("settled")

    def test_preexisting_request(self):
        token, _ = self.adm.decide(lambda: (None, None))
        self.assertEqual(self.request(), (None, b"503"))
        self.adm.finish(token, True)
        with self.assertRaises(ValueError):
            self.verify("headers")

    def test_no_implicit_completion(self):
        self.verify("headers")
        with self.assertRaises(ValueError):
            self.verify("body")
        self.assertEqual(self.trace.phase, "failed")

    def test_early_settle(self):
        self.adm.finish(self.start(), True)
        with self.assertRaises(ValueError):
            self.verify("settled")

    def test_accounting_fault_is_preserved_and_terminal(self):
        self.verify("headers")
        self.request()
        for unknown, pending in ((3, 0), (2, 1), (3, 1)):
            with self.subTest(unknown=unknown, pending=pending):
                witness = copy.copy(self.trace)
                row, begin, end = self.read()
                row.update(unknown=unknown, pending=pending, active=3 - unknown)
                with self.assertRaises(ValueError) as first:
                    witness.observe(row, begin, end)
                self.assertEqual(witness.phase, "failed")
                self.assertEqual(first.exception.mismatch, dict(
                    field="accounting", phase="headers", prior=2, unknown=unknown,
                    pending=pending, begin_ns=begin, at_ns=row["at"], end_ns=end))
                with self.assertRaises(ValueError):
                    witness.observe(*self.read(), event="body", proof=True)

    def test_delivery_waits_for_gateway_after_client_exit(self):
        token = self.start()
        self.assertEqual(self.verify("delivered", OK), "finishing")
        self.assertEqual(self.verify(), "finishing")
        self.adm.finish(token, True)
        self.assertEqual(self.verify(), "delivered")
        self.assertEqual(self.verify("settled"), "settled")

    def test_terminal_changes(self):
        self.start()
        for change in (dict(pending=1), dict(pid=43), dict(generation="b"*32),
                       dict(revision=3), dict(interval=None), dict(active=True),
                       dict(unknown=3, completed=4), dict(active=2, admitted=9),
                       dict(active=0, admitted=7), dict(refused=-1)):
            with self.subTest(change=change):
                witness = copy.copy(self.trace)
                row, begin, end = self.read()
                with self.assertRaises(ValueError):
                    witness.observe(row | change, begin, end)
                with self.assertRaises(ValueError):
                    witness.observe(row, begin, end)

    def test_wrong_window_and_late_sample(self):
        with self.assertRaises(ValueError):
            self.slot.decide(self.adm, lambda: (None, None), pending=0,
                             match=lambda *args: True)
        row, begin, end = self.read()
        with self.assertRaises(ValueError):
            self.trace.observe(row, begin, begin+50_000_000)


if __name__ == "__main__":
    unittest.main()
