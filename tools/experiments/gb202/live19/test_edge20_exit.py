"""Replay the captured tmux 3.4 CPU cases without running a user unit."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edge20_exit import complete_exit

ORDERED = dict(mode="ordered", stop_ms=366.599, rc=0, empty=True, records={
    "target": dict(ms=123.405),
    "enter": dict(ms=123.849, foreground=True),
    "exit": dict(ms=324.463, foreground=True),
    "departed": dict(ms=330.279),
    "witness": dict(ms=343.678, status=0),
})


class ExitProof(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(complete_exit(ORDERED))

    def test_command_success_is_insufficient(self):
        for reason in ("identity", "timeout"):
            report = dict(ORDERED, records={"refused": dict(reason=reason)})
            self.assertFalse(complete_exit(report))
        self.assertFalse(complete_exit(dict(ORDERED, records={"enter": dict(ms=8.78)})))

    def test_missing(self):
        for name in ORDERED["records"]:
            report = deepcopy(ORDERED)
            del report["records"][name]
            self.assertFalse(complete_exit(report))

    def test_nonzero_or_wrong_type(self):
        for value in (143, 1, None, False, "0"):
            report = deepcopy(ORDERED)
            report["records"]["witness"]["status"] = value
            self.assertFalse(complete_exit(report))

    def test_bad_timeline(self):
        for value in (330.279, 0, 366.599, float("nan")):
            report = deepcopy(ORDERED)
            report["records"]["witness"]["ms"] = value
            self.assertFalse(complete_exit(report))

    def test_terminal_or_membership(self):
        report = deepcopy(ORDERED)
        report["records"]["exit"]["foreground"] = False
        for bad in (report, dict(ORDERED, empty=False), dict(ORDERED, rc=1)):
            self.assertFalse(complete_exit(bad))

    def test_budget(self):
        for elapsed in (3500, -1, float("inf")):
            self.assertFalse(complete_exit(dict(ORDERED, stop_ms=elapsed)))
