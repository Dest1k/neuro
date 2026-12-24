# SPDX-License-Identifier: MIT
"""Offline PAIR278 text checks. Never load a session or call the operator."""
import ast
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import (
    mandate259, next278, pair249, prepare259, resume265, session,
)


ROOTS = {k: os.getenv("WINDOW238_" + k) for k in ("SESSION", "OPERATOR", "RETIRE")}
ORIGIN = "a"*64
BUILDER = "b"*64
WORKER = "synthetic worker"


class Invalid(unittest.TestCase):
    def test_bad_arguments_and_unknown_template(self):
        for source, leg in (("", "A"), (None, "B"), ("", "b"), ("", []),
                            ("v81=P('/kit/B')\n", "A"), ("v81=P('/kit/../B')\n", "B")):
            with self.assertRaises(ValueError):
                next278.adapt(source, leg)


@unittest.skipUnless(all(ROOTS.values()), "provide pinned session inputs")
class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = {k: Path(v).read_text() for k, v in ROOTS.items()}
        cls.before, cls.after = {}, {}
        for leg in ("A", "B"):
            text = session.adapt(raw["SESSION"], raw["OPERATOR"], pair249.schedule(leg),
                                 retire=raw["RETIRE"])
            if leg == "B":
                text = resume265.with_worker_pin(text, WORKER)
            text = prepare259.adapt(text, leg, after_b50=True, builder_sha=BUILDER, origin_sha=ORIGIN)
            text = mandate259.adapt(text, leg, "/test/pair278", after_b50=True)
            cls.before[leg] = text
            cls.after[leg] = next278.adapt(text, leg)

    def test_control_and_pins(self):
        for leg, text in self.after.items():
            self.assertIn(mandate259._CONTROL.format(control="PAIR278", result="RENDER276-RESULT1"), text)
            self.assertIn("assert 'received' in known('RENDER276-RESULT1',event)", text)
            self.assertNotIn("PAIR261-RESULT1", text)
            self.assertNotIn("PAIR266", text)
            self.assertIn(f"v81=P('/test/pair278/{leg}')", text)
            self.assertIn(f"origin259='{ORIGIN}'", text)
            self.assertIn(f"assert sha(builder)=='{BUILDER}'", text)
            pin = sha256(WORKER.encode()).hexdigest() if leg == "B" else resume265.W32
            self.assertIn(f"sha(f/'release/worker25.py')=='{pin}'", text)

    def test_only_new_operations(self):
        for leg, text in self.after.items():
            funcs = {node.name: node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)}
            args = ("b52", "B", None) if leg == "B" else ("a43", "A", "b52")
            self.assertEqual(ast.literal_eval(funcs["prepare"].body[0].test.comparators[0]), args)
            self.assertEqual(ast.literal_eval(funcs["run"].body[0].test.comparators[0]), args[0])
            delivery = funcs["deliver"].body[0]
            if leg == "A":
                self.assertIsInstance(delivery, ast.Raise)
            else:
                self.assertEqual(ast.literal_eval(delivery.test.comparators[0]), "b52")
            prepare = ast.get_source_segment(text, funcs["prepare"])
            for name in ("b49", "b50", "b51"):
                guard = f"assert generation!=get(p/'{name}/binding.json')['generation']"
                self.assertLess(prepare.index(guard), prepare.index("ns['prepare259']"))
            self.assertIn("assert previous is None or generation!=previous['generation252']", prepare)

    def test_retirement_and_pair_evidence(self):
        b, a = self.after["B"], self.after["A"]
        self.assertIn("assert last==p/'b51' and ref is None and name=='b52'", b)
        self.assertIn(prepare259._B51.split("\n", 1)[1], b)
        self.assertIn("assert config_origin==origin259==get(intent)['return_check']", b)
        self.assertIn("assert origin==fresh", b)
        self.assertIn("assert ref=='b52' and name=='a43'\n" + prepare259._A, a)
        self.assertIn("assert cert['success'] and cert['accounting']['control_delivered']", a)
        self.assertIn("assert cert['comparison_eligible'] is True", a)
        self.assertIn("assert prior['config_origin']==origin259", a)
        self.assertNotIn("assert ref=='b51'", a)

    def test_reject_drift_replay_or_wrong_leg(self):
        for leg, text in self.before.items():
            for bad in (self.after[leg], self.before["A" if leg == "B" else "B"],
                        text.replace("PAIR266", "PAIR278"), text.replace("command_check_stop", "other"),
                        text.replace("b50/binding.json", "b49/binding.json"),
                        text.replace("return_check", "wrong"), text.replace(ORIGIN, "x"*64),
                        text.replace("/test/pair278", "/test/astra-scale26-pair266"),
                        text.replace("assert cert['success']", "assert True"),
                        text.replace("worker_restored", "other"), text + "\n"):
                with self.assertRaises(ValueError):
                    next278.adapt(bad, leg)
