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
        base = {leg: session.adapt(read("SESSION"), cls.operator, pair249.schedule(leg),
                                   retire=read("RETIRE")) for leg in ("A", "B")}
        cls.inputs = {k: prepare259.adapt(v, k, **PINS) for k, v in base.items()}
        cls.resumed = {k: prepare259.adapt(v, k, continuation=True, **PINS) for k, v in base.items()}
        cls.recovered = {k: prepare259.adapt(v, k, after_b50=True, **PINS) for k, v in base.items()}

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

    def test_pair261_control_and_receipt(self):
        for leg, raw in self.resumed.items():
            text = mandate259.adapt(raw, leg, "/fixture", continuation=True)
            self.assertIn("eid=event+'-PAIR261'", text)
            self.assertIn("eid,reply+'-PAIR259-RESULT1']", text)
            self.assertIn("assert 'received' in receipts(eid,'sol',mm)", text)
            self.assertNotIn("JOIN252-RESULT1", text)
            self.assertIn("assert not os.path.lexists(pending)", text)
            self.assertIn("assert last==new_open()", text)
            self.assertIn("api['command_check_stop']", text)
            self.assertIn("ref.read_text().splitlines().count(root)==1", text)
            args = ("b50", "B", None) if leg == "B" else ("a43", "A", "b50")
            self.assertIn(f"assert (name,leg,ref)=={args!r}", text)
            self.assertIn(f"assert name=={args[0]!r} and name=='b50'", text)
            launch = session._assemble_verified(text, self.operator)
            self.assertIn("_pair_link(folder,bind,last)", launch)
            compile(launch, "<launch>", "exec")
            funcs = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)
                     and n.name in ("prepare", "run", "deliver", "reply_ok")]
            calls, receipts = [], []
            ns = dict(known=lambda *a: calls.append(a) or receipts, event="assignment")
            exec(compile(ast.Module(funcs, []), "<wrong>", "exec", optimize=0), ns)
            with self.assertRaises(AssertionError):
                ns["reply_ok"]()
            receipts.append("received")
            self.assertTrue(ns["reply_ok"]())
            self.assertEqual(calls, [("PAIR259-RESULT1", "assignment")]*2)
            for fn in ("run", "deliver"):
                with self.assertRaises(AssertionError):
                    ns[fn]("b49")
            with self.assertRaises(AssertionError):
                ns["prepare"]("b49", "B") if leg == "B" else ns["prepare"]("a43", "A", "b49")

    def test_pair266_requires_the_result_and_new_worker(self):
        for leg, raw in self.recovered.items():
            text = mandate259.adapt(raw, leg, "/fixture", after_b50=True)
            self.assertIn("eid=event+'-PAIR266'", text)
            self.assertIn("eid,reply+'-PAIR261-RESULT1']", text)
            self.assertIn("assert 'received' in receipts(eid,'sol',mm)", text)
            self.assertIn("api['command_check_stop']", text)
            self.assertIn("ref.read_text().splitlines().count(root)==1", text)
            args = ("b51", "B", None) if leg == "B" else ("a43", "A", "b51")
            self.assertIn(f"assert (name,leg,ref)=={args!r}", text)
            self.assertIn(f"assert name=={args[0]!r} and name=='b51'", text)
            launch = session._assemble_verified(text, self.operator)
            self.assertIn("_pair_link(folder,bind,last)", launch)
            compile(launch, "<launch>", "exec")
            funcs = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)
                     and n.name in ("prepare", "run", "deliver", "reply_ok")]
            receipts = {("PAIR261-CAUSE1", "assignment"), ("PAIR261-ABORT1", "assignment")}
            ns = dict(known=lambda *a: ["received"] if a in receipts else [], event="assignment")
            exec(compile(ast.Module(funcs, []), "<wrong>", "exec", optimize=0), ns)
            with self.assertRaises(AssertionError):
                ns["reply_ok"]()
            receipts.add(("PAIR261-RESULT1", "assignment"))
            self.assertTrue(ns["reply_ok"]())
            for worker in ("b49", "b50"):
                for fn in ("run", "deliver"):
                    with self.assertRaises(AssertionError):
                        ns[fn](worker)
                with self.assertRaises(AssertionError):
                    ns["prepare"](worker, "B") if leg == "B" else ns["prepare"]("a43", "A", worker)

    def test_refuse_mixed_modes(self):
        for leg in ("A", "B"):
            modes = [(self.inputs[leg], {}), (self.resumed[leg], dict(continuation=True)),
                     (self.recovered[leg], dict(after_b50=True))]
            for raw, expected in modes:
                with self.assertRaises(ValueError):
                    mandate259.adapt(raw, "B" if leg == "A" else "A", "/fixture", **expected)
                for mode in [m for _, m in modes if m != expected] + [
                    dict(continuation=1), dict(after_b50=1), dict(continuation=True, after_b50=True)
                ]:
                    with self.subTest(leg=leg, expected=expected, mode=mode), self.assertRaises(ValueError):
                        mandate259.adapt(raw, leg, "/fixture", **mode)

    def test_reject_stale_source(self):
        raw = self.inputs["B"]
        for broken in (raw.replace("work1()", "other()"), raw.replace(session.CHARTER_SHA256, "0"),
                       raw.replace("command_check_stop", "missing"), raw.replace("known('PAIR1'", "known('OTHER'")):
            with self.assertRaises(ValueError):
                mandate259.adapt(broken, "B", "/fixture")
