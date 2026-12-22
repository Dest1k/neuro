"""Synthetic event reordering for ACCEPT40. No network, site or GPU."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from control_slot import ControlSlot
from control_witness import ControlWitness
from direct_series import rejected_pairs48
from first_fault import Fault, FirstFault
from gateway_admission3 import Admission


class Fixture:
    def __init__(self):
        self.adm = Admission()
        self.slot = ControlSlot()
        self.lease = 10, 1_000_000_000
        self.ns = 11
        self.adm.admitted, self.adm.completed, self.adm.unknown = 7, 5, 2
        self.trace = ControlWitness(42, "a" * 32, self.lease, *self.read())
        self.trace.observe(*self.read(), event="headers")
        self.token, refusal = self.slot.decide(
            self.adm, lambda: (list(self.lease), b"503"), pending=0,
            match=lambda *args: True,
        )
        assert refusal is None
        self.faults = FirstFault()
        self.events = []

    def read(self):
        self.ns += 5
        row = self.adm.snapshot(list(self.lease), 0)
        row.update(at=self.ns, pid=42, generation="a" * 32)
        return row, self.ns - 1, self.ns + 1

    def direct_fault(self):
        fault = rejected_pairs48([("sender", 10)], 30, 50)
        self.events.append("direct")
        self.faults.record(fault, "trial")
        return fault

    def cancel_marker(self):
        self.events.append(("cancel-before-body", self.token, self.ns))

    def cancel(self):
        self.adm.finish(self.token, False)
        with self.assert_accounting() as caught:
            self.trace.observe(*self.read())
        fault = caught.exception
        self.events.append("accounting")
        self.faults.record(fault, "trial")
        return fault

    def assert_accounting(self):
        case = unittest.TestCase()
        return case.assertRaises(ValueError)

    def report(self):
        try:
            self.faults.check()
        except Fault as fault:
            return fault.mismatch
        raise AssertionError("missing fault")


class Interim77(unittest.TestCase):
    def test_normal_own_headers_are_not_a_fault(self):
        fixture = Fixture()
        self.assertEqual(fixture.trace.observe(*fixture.read()), "headers")
        self.assertEqual((fixture.adm.admitted, fixture.adm.completed, fixture.adm.unknown),
                         (8, 5, 2))
        self.assertEqual(fixture.trace.phase, "headers")

    def test_cancel_marker_distinguishes_secondary_own_unknown(self):
        fixture = Fixture()
        direct = fixture.direct_fault()
        fixture.cancel_marker()
        accounting = fixture.cancel()
        self.assertEqual(direct.mismatch["field"], "direct")
        self.assertEqual(accounting.mismatch, dict(
            field="accounting", phase="headers", prior=2, unknown=3, pending=0,
            begin_ns=25, at_ns=26, end_ns=27))
        self.assertEqual((fixture.adm.admitted, fixture.adm.completed, fixture.adm.unknown),
                         (8, 5, 3))
        report = fixture.report()
        self.assertEqual(report["first"]["code"], "direct check before body")
        self.assertEqual(report["later"][0]["code"], "unverified application barrier")
        self.assertEqual([event if type(event) is str else event[0]
                          for event in fixture.events],
                         ["direct", "cancel-before-body", "accounting"])

    def test_reversed_order_cannot_be_attributed_to_direct_fault(self):
        fixture = Fixture()
        accounting = fixture.cancel()
        fixture.direct_fault()
        fixture.cancel_marker()
        report = fixture.report()
        self.assertEqual(accounting.mismatch["field"], "accounting")
        self.assertEqual(report["first"]["code"], "unverified application barrier")
        self.assertEqual(report["later"][0]["code"], "direct check before body")
        self.assertEqual([event if type(event) is str else event[0]
                          for event in fixture.events],
                         ["accounting", "direct", "cancel-before-body"])


if __name__ == "__main__":
    unittest.main()
