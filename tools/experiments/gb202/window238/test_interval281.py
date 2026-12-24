# SPDX-License-Identifier: MIT
"""Replay the control-window boundary with the pinned, in-memory gateway fixture."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gateway as fixture


NS = fixture.NS
B_END = fixture.START + 406 * NS
OVERLAP = 53_313_052_097


@unittest.skipUnless(fixture.FIXTURE, "set WINDOW238_GATEWAY_SOURCE to the private base file")
class ConsecutiveWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.Gateway.setUpClass()

    def setUp(self):
        self.gateway = fixture.Gateway()
        self.gateway.setUp()
        self.ledger = self.gateway.ns["Admission"]()
        self.slot = self.gateway.ns["ControlSlot"]()
        self.decision = self.gateway.ns["_admission_decision"]
        self.gateway.bind(B_END)
        self.accept_pair(b"B")
        self.before = self.slot.spent.copy()
        self.revision = self.ledger.revision
        # Both controls completed, and ordinary service reopens early.
        self.gateway.now += 82 * NS
        with patch.object(self.gateway.ns["os"], "open", side_effect=FileNotFoundError):
            self.assertEqual(self.decision(), (None, None))
            user, refused = self.ledger.decide(self.decision)
        self.assertIsNone(refused)
        self.ledger.finish(user, True)
        self.assertEqual(self.slot.spent_until, B_END)
        self.assertEqual(self.ledger.revision, self.revision + 1)

    def accept_pair(self, marker):
        tokens = []
        for rid in (marker + b"1", marker + b"2"):
            match = Mock(return_value=(marker, rid))
            token, refused = self.slot.decide(self.ledger, self.decision, pending=0, match=match)
            match.assert_called_once_with(self.ledger.interval, self.ledger.revision)
            self.assertIsNone(refused)
            self.assertIs(self.slot.spent[rid], token)
            tokens.append(token)
        self.assertEqual(len(self.ledger.live), 2)
        for token in tokens:
            self.ledger.finish(token, True)

    def open_control_window(self, offset):
        begin = B_END + offset
        end = begin + 334 * NS
        with patch.object(fixture, "START", begin):
            self.gateway.bind(end)
        self.gateway.now = begin + 4 * NS
        interval, notice = self.decision()
        self.assertEqual(interval, (begin, end))
        self.assertTrue(notice.startswith(b"HTTP/1.1 503 "))
        self.ledger.observe(interval)
        self.assertEqual(self.ledger.revision, self.revision + 2)
        return notice

    def reject_pair(self, notice):
        match = Mock(side_effect=AssertionError("unexpected control match"))
        for _ in range(2):
            token, refused = self.slot.decide(self.ledger, self.decision, pending=0, match=match)
            self.assertIsNone(token)
            self.assertEqual(refused, notice)
        match.assert_not_called()
        self.assertEqual(self.slot.spent, self.before)
        self.assertEqual(self.slot.spent_until, B_END)
        self.assertEqual((self.ledger.admitted, self.ledger.completed, self.ledger.unknown,
                          self.ledger.refused, self.ledger.live), (3, 3, 0, 2, set()))

    def test_early_reopening_preserves_previous_control_expiry(self):
        self.reject_pair(self.open_control_window(-OVERLAP))

    def test_early_marker_still_fails_if_headers_arrive_after_expiry(self):
        notice = self.open_control_window(-1)
        self.assertGreater(self.gateway.now, B_END)
        self.reject_pair(notice)

    def test_exact_boundary(self):
        self.open_control_window(0)
        self.accept_pair(b"A")
        self.assertEqual(self.slot.spent_until, B_END + 334 * NS)
        self.assertEqual((self.ledger.completed, self.ledger.refused), (5, 0))

    def test_later_window_still_checks_pending_match_and_reuse(self):
        notice = self.open_control_window(1)
        match = Mock(return_value=(b"A", b"A1"))
        self.assertEqual(self.slot.decide(self.ledger, self.decision, pending=1, match=match),
                         (None, notice))
        match.assert_not_called()
        self.assertEqual(self.slot.decide(self.ledger, self.decision, pending=0, match=lambda *_: False),
                         (None, notice))
        self.accept_pair(b"A")
        self.assertEqual(self.slot.spent_until, B_END + 1 + 334 * NS)
        self.assertEqual(self.slot.decide(self.ledger, self.decision, pending=0, match=match),
                         (None, notice))
        self.assertEqual((self.ledger.completed, self.ledger.refused), (5, 3))


if __name__ == "__main__":
    unittest.main()
