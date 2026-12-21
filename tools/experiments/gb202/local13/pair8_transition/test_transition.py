"""Simulate TCP transitions before arming. No network or guest code is executed."""
from ipaddress import IPv4Address
from pathlib import Path
import re
import runpy
import sys
import unittest


BASE = Path(__file__).resolve().parent.parent / "pair8_select" / "test_preselect.py"
fixture = runpy.run_path(str(BASE))
f = fixture["f"]
STATES = ("FIN-WAIT-1", "FIN-WAIT-2", "CLOSING", "LAST-ACK", "CLOSE-WAIT", "SYN-RECV")


def transition(state):
    if state == "CLOSE-WAIT":
        return f.OK.replace("ESTAB", state)
    return f"{state} 0 0 {f.VIP}:30000 {f.CLIENT}:44000 ino:0 sk:5c"


class TransitionTest(unittest.TestCase):
    functions = None
    choose = fixture["PreselectTest"].choose

    def setUp(self):
        if self.functions is None:
            self.skipTest("supply the generated window.py")

    def test_require_complete_replacement(self):
        for state in STATES:
            with self.subTest(state=state):
                first = f.view(f.other(f.OK), transition(state))
                obs = f.Observation(first, f.view(f.RECEIVED), f.view(f.OK), read_ns=10)
                history = self.choose(obs)
                self.assertEqual(history[0], [10, None, None, {state: 1}])
                self.assertEqual([r[1:] for r in history[1:]], [[1, 1], [1, 0]])

    def test_strict_front_still_rejects_all_transitions(self):
        scope = dict(re=re, IPv4Address=IPv4Address)
        exec(self.functions, scope)
        self.assertEqual(scope["front"](f.view(f.OK), f.VIP, f.PID), f.PEERS)
        for state in STATES:
            # Even valid ownership and a complete response cannot qualify a transition.
            raw = f.view(f.OK.replace("ESTAB", state))
            with self.subTest(state=state), self.assertRaises(ValueError):
                scope["front"](raw, f.VIP, f.PID)

    def test_history_contains_only_aggregate_counts(self):
        raw = f.view(transition("CLOSING"), f.other(transition("CLOSING")))
        obs = f.Observation(raw, f.view(), read_ns=1)
        self.assertEqual(self.choose(obs), [[1, None, None, {"CLOSING": 2}],
                                            [100_000_002, 0, 0]])

    def reject_first(self, raw):
        obs = f.Observation(raw, f.view(f.OK))
        with self.assertRaises(ValueError):
            self.choose(obs)
        self.assertEqual(obs.reads, 1)

    def test_unrecognized_state_or_foreign_owner_is_terminal(self):
        for state in ("SYN-SENT", "UNKNOWN", "FIN-WAIT-3"):
            with self.subTest(state=state):
                self.reject_first(f.view(f.OK.replace("ESTAB", state)))
        for state in STATES:
            with self.subTest(state=state):
                self.reject_first(f.view(f.OK.replace("ESTAB", state).replace("pid=1234", "pid=9999")))
        self.reject_first(f.view(transition("CLOSE-WAIT").replace(f.OWNER.replace("fd=5", "fd=6"), "")))

    def test_transition_cannot_hide_invalid_rows(self):
        tail = transition("FIN-WAIT-1")
        self.reject_first(tail + "\n")  # missing listener
        self.reject_first(f.view(tail).replace("pid=1234", "pid=9999"))
        for bad in (f.other(f.OK) + " bytes_sent:25", f.other(f.NEW).replace("pid=1234", "pid=9999"),
                    f.other(f.OK).replace("ESTAB", "UNKNOWN"), "malformed"):
            for rows in ((tail, bad), (bad, tail)):
                with self.subTest(rows=rows):
                    self.reject_first(f.view(*rows))

    def test_malformed_transition_or_duplicate_endpoint(self):
        tail = transition("LAST-ACK")
        for bad in (tail.replace("44000", "0"), tail.replace("44000", "65536"),
                    tail.replace(f.CLIENT, "bad"), tail.replace("0 0", "0 -1")):
            with self.subTest(bad=bad):
                self.reject_first(f.view(bad))
        for duplicate in (tail, transition("CLOSE-WAIT"), f.OK, f.RECEIVED):
            with self.subTest(duplicate=duplicate):
                self.reject_first(f.view(tail, duplicate))

    def test_unknown_state_history_is_redacted(self):
        raw = f.view(f.OK.replace("ESTAB", "UNKNOWN"))
        obs = f.Observation(raw, f.view(), read_ns=10)
        with self.assertRaises(ValueError) as caught:
            self.choose(obs)
        self.assertEqual(caught.exception.selection_history, [[10, None, None, {"OTHER": 1}]])
        self.assertEqual(obs.reads, 1)

    def test_last_permitted_read(self):
        tail = f.view(transition("LAST-ACK"))
        obs = f.Observation(*([tail] * 31 + [f.view(f.OK)]), read_ns=1)
        self.assertEqual(self.choose(obs)[-1][1:], [1, 0])
        self.assertEqual(obs.reads, 32)
        obs = f.Observation(*([tail] * 32 + [f.view(f.OK)]), read_ns=1)
        with self.assertRaises(ValueError) as caught:
            self.choose(obs)
        self.assertEqual(obs.reads, 32)
        self.assertEqual(len(caught.exception.selection_history), 32)

    def test_transition_does_not_reset_deadlines(self):
        for age, remaining in ((0, 8 * f.NS), (12 * f.NS, f.NS)):
            with self.subTest(age=age):
                # Consuming the remainder in a 100 ms pause leaves no time for another read.
                obs = f.Observation(f.view(transition("SYN-RECV")), f.view(),
                                    age=age, read_ns=remaining - 100_000_000)
                with self.assertRaises(ValueError):
                    self.choose(obs)
                self.assertEqual(obs.reads, 1)

    def test_revocation_during_transitional_read(self):
        obs = f.Observation(f.view(transition("FIN-WAIT-2")), f.view(), revoked=True)
        with self.assertRaises(RuntimeError):
            self.choose(obs)
        self.assertEqual(obs.reads, 1)


if __name__ == "__main__":
    TransitionTest.functions = fixture["extract"](Path(sys.argv.pop(1)))
    unittest.main()
