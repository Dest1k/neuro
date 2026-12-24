# SPDX-License-Identifier: MIT
"""Offline checks for the sealed pair. No actual operator or site calls."""
import ast
from pathlib import Path, PurePosixPath
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import mandate259, pair249, prepare259, session
from test_prepare259 import ROOTS, PINS


@unittest.skipUnless(all(ROOTS.values()), "provide pinned session inputs")
class Mandate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def read(k):
            return Path(ROOTS[k]).read_text()

        cls.operator = read("OPERATOR")
        cls.inputs = {leg: prepare259.adapt(
            session.adapt(read("SESSION"), cls.operator, pair249.schedule(leg),
                          retire=read("RETIRE")), leg, **PINS) for leg in ("A", "B")}

    def test_paired_scope(self):
        for leg, raw in self.inputs.items():
            text = mandate259.adapt(raw, leg, PurePosixPath("/fixture"))
            launch = session._assemble_verified(text, self.operator)
            self.assertIn("last=new_open()", launch)
            self.assertIn("_pair_link(folder,bind,last)", launch)
            self.assertIn("current();continuity()", launch)
            self.assertIn("api['command_check_stop']", text)
            self.assertIn("sha(ch)=='" + session.CHARTER_SHA256, text)
            self.assertIn("sha(scope)=='" + session.SCOPE_SHA256, text)
            self.assertIn("assert not os.path.lexists(pending)", text)
            self.assertIn("('STOP','REVOKE','CANCEL','cancel-request.json')", text)
            self.assertNotIn("inbox').glob", text)
            self.assertNotIn("work1()", text)
            self.assertIn("known('JOIN252-RESULT1',event)", text)
            self.assertIn(f"v81=P('/fixture/{leg}')", text)
            self.assertIn("ref.read_text().splitlines().count(root)==1", text)
            self.assertIn("if not __debug__:", text)
            compile(launch, "<launch>", "exec")

    def test_wrong_operation(self):
        for leg, raw in self.inputs.items():
            text = mandate259.adapt(raw, leg, "/fixture")
            tree = ast.parse(text)
            ns = {}
            funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name in ("prepare", "run", "deliver")]
            exec(compile(ast.Module(funcs, []), "<wrong>", "exec", optimize=0), ns)
            for name in ("b48", "a42", "b49" if leg == "A" else "a43"):
                for fn in ("prepare", "run", "deliver"):
                    with self.assertRaises(AssertionError):
                        ns[fn](name, leg) if fn == "prepare" else ns[fn](name)
            with self.assertRaises(AssertionError):
                ns["prepare"]("a43" if leg == "A" else "b49", leg, "b48")

    def test_reject_stale_source(self):
        raw = self.inputs["B"]
        for broken in (raw.replace("work1()", "other()"), raw.replace(session.CHARTER_SHA256, "0"),
                       raw.replace("command_check_stop", "missing"), raw.replace("known('PAIR1'", "known('OTHER'")):
            with self.assertRaises(ValueError):
                mandate259.adapt(broken, "B", "/fixture")
