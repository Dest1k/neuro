"""Simulate the complete supervisor function without executing the guest module."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


NS = 10**9


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        self.trace = []
        self.rows = {"plan": {"created": 0, "issue": "trial"}, "rehearsed": {}}
        self.t = NS
        self.fault = None
        self.inv = "example"

    def record(self, key, value):
        self.assertNotIn(key, self.rows)
        self.trace.append(key)
        self.rows[key] = value

    def active(self):
        if self.fault == "recall" and "props" in self.trace:
            raise RuntimeError("recalled")

    def selection(self, created):
        self.assertEqual(created, 0)
        self.trace.append("passive")
        self.t += 7 * NS
        if self.fault == "unresolved":
            raise ValueError("unresolved")
        return [[7 * NS, 3, 0]]

    def intake(self, plan):
        self.trace.append("intake")
        self.assertEqual(plan, self.rows["plan"])
        if self.fault == "intake":
            raise AssertionError("intake")
        return "reader"

    def properties(self, *args):
        self.trace.append("props")
        if self.fault == "late":
            self.t = 15 * NS
        return ("MainPID=1\nRuntimeMaxUSec=1min 55s\nRestart=no\nKillMode=control-group\n"
                "TimeoutStopUSec=3min\nExecStopPost=argv[]=reopen")

    def sleep(self, duration):
        self.assertEqual(duration, .1)
        self.t += 16 * NS if self.fault == "no-go" else NS
        if self.fault != "no-go":
            self.record("go", dict(at=self.t, inv="other" if self.fault == "wrong-go" else self.inv))

    def cut(self, plan, reader, stamp):
        self.assertEqual(plan, self.rows["plan"])
        self.assertEqual(reader, "reader")
        self.assertEqual(stamp, self.rows["go"]["at"])
        self.trace.append("fresh-checks")
        return self.t

    def exercise(self):
        scope = dict(identities=lambda:self.trace.append("identity"), preselect=self.selection,
                     intake=self.intake, cut_and_drain=self.cut)
        mock = dict(NS=NS, read=self.rows.__getitem__, have=self.rows.__contains__,
                    record=self.record, now=lambda:self.t, command=self.properties, UNIT="test",
                    site=lambda _:scope, table=lambda n:n, present=lambda _:False, validate=lambda _:None,
                    post_cmd=lambda _:"reopen", require_active=self.active, revoked=lambda _:True,
                    os=SimpleNamespace(getpid=lambda:1, environ={"INVOCATION_ID":self.inv}),
                    Path=lambda _:SimpleNamespace(read_text=lambda:")"+" 0"*20),
                    time=SimpleNamespace(sleep=self.sleep))
        exec(SUPERVISOR, mock)
        mock["supervisor"]("trial")

    def test_strict_order(self):
        self.exercise()
        self.assertEqual(self.trace, ["identity", "passive", "selection", "intake", "props",
                                      "armed", "go", "fresh-checks"])
        self.assertNotIn("samples", self.rows["armed"])

    def test_no_arm(self):
        for fault, error in (("late", AssertionError), ("recall", RuntimeError),
                             ("unresolved", ValueError), ("intake", AssertionError)):
            with self.subTest(fault=fault):
                self.setUp()
                self.fault = fault
                with self.assertRaises(error):
                    self.exercise()
                self.assertNotIn("armed", self.rows)
                self.assertNotIn("fresh-checks", self.trace)

    def test_no_go_before_selection(self):
        self.rows["go"] = dict(inv=self.inv, at=1)
        with self.assertRaises(AssertionError):
            self.exercise()
        self.assertFalse(self.trace)

    def test_missing_rehearsal(self):
        self.rows.pop("rehearsed")
        with self.assertRaises(AssertionError):
            self.exercise()
        self.assertFalse(self.trace)

    def test_go_is_still_required(self):
        for fault in ("no-go", "wrong-go"):
            with self.subTest(fault=fault):
                self.setUp()
                self.fault = fault
                with self.assertRaises(AssertionError):
                    self.exercise()
                self.assertIn("armed", self.rows)
                self.assertNotIn("fresh-checks", self.trace)


if __name__ == "__main__":
    tree = ast.parse(Path(sys.argv.pop(1)).read_bytes())
    node, = (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "supervisor")
    SUPERVISOR = compile(ast.Module(body=[node], type_ignores=[]), "supervisor", "exec")
    unittest.main()
