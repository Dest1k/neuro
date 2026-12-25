"""All children and markers belong to one temporary fixture."""
import unittest
from .recovery666 import exercise


class Recovery(unittest.TestCase):
    def run_case(self, case, cause, seen, status="returned"):
        result = exercise(case)
        self.assertEqual(result["cause"], cause)
        self.assertEqual(result["crashed"], cause == "eof")
        self.assertEqual(result["seen"], set(seen.split()))
        self.assertTrue(result["fenced"])
        self.assertEqual(result["baseline"], "loaded")
        self.assertEqual(result["status"], status)
        if status == "returned":
            self.assertEqual(result["remaining"], {})
        return result["remaining"]

    def test_loss_before_hold(self):
        self.run_case("before_hold", "eof", "closed")

    def test_loss_after_hold(self):
        self.run_case("after_hold", "eof", "closed hold")

    def test_no_retry_with_unresolved_intent(self):
        left = self.run_case("unknown", "eof", "closed hold intent", "unknown")
        self.assertEqual(left, {"closed": "", "hold": ""})

    def test_deadline_cannot_prove_exit(self):
        left = self.run_case("deadline_unknown", "deadline", "closed hold intent", "unknown")
        self.assertEqual(left, {"closed": "", "hold": ""})

    def test_fault_cannot_prove_exit(self):
        left = self.run_case("fault_unknown", "fault", "closed hold intent", "unknown")
        self.assertEqual(left, {"closed": "", "hold": ""})

    def test_loss_after_exit_receipt(self):
        self.run_case("after_exit", "eof", "closed hold intent exited")

    def test_reported_fault(self):
        self.run_case("fault", "fault", "closed hold")

    def test_deadline_with_live_author(self):
        self.run_case("deadline", "deadline", "closed hold")

    def test_replaced_marker(self):
        left = self.run_case("foreign", "done", "closed hold", "foreign")
        self.assertEqual(left, {"closed": "", "hold": "unrelated"})

    def test_orderly_return(self):
        self.run_case("clean", "done", "closed hold intent exited")

    def test_no_arbitrary_inputs(self):
        with self.assertRaises(ValueError):
            exercise("other")
