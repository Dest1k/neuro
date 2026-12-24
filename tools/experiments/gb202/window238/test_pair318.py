# SPDX-License-Identifier: MIT
"""Offline binding and archive replay. No operator entry or network."""
import ast
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import pair318, session, test_clock306
from tools.experiments.gb202.window238.test_interval304 import configuration, digest, read
from tools.experiments.gb202.window238.test_interval312 import definitions


def literal(root, leg, key):
    tree = ast.parse((root / leg / "build81.py").read_text())
    value, = (ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == key)
    return value


class Reject(unittest.TestCase):
    def test_wrong_inputs(self):
        for leg, root, pin in (("A", "astra-scale26-pair318", "0"*64),
                               ("B", "/astra-scale26-entry310", "0"*64),
                               ("B", "/astra-scale26-pair318", pair318.BUILDERS["B"]),
                               ("A", "/astra-scale26-pair318", "0"*64)):
            with self.assertRaises(ValueError):
                pair318.adapt("unrelated", leg, root, pin)


@unittest.skipUnless(all("WINDOW238_"+name in os.environ
                         for name in ("KIT310", "KIT318", "A51", "OPERATOR")), "private archive")
class Replay(unittest.TestCase):
    def setUp(self):
        self.base, self.new, self.last, self.operator = [
            Path(os.environ["WINDOW238_"+name])
            for name in ("KIT310", "KIT318", "A51", "OPERATOR")]
        self.assertEqual(digest(self.new / "SHA256SUMS"),
                         "86d3896168a8ee93cdddb120511ac3653611647088d8340839730e64fcbf1137")
        for line in (self.new / "SHA256SUMS").read_text().splitlines():
            pin, name = line.split("  ")
            self.assertEqual(digest(self.new / name), pin)

    def test_fresh_binding_same_workload(self):
        for leg in ("A", "B"):
            base = (self.base / leg / "session81.py").read_text()
            pin = digest(self.new / leg / "build81.py")
            s = pair318.adapt(base, leg, self.new, pin)
            self.assertEqual(s, (self.new / leg / "session81.py").read_text())
            self.assertIn("eid=event+'-PAIR318'", s)
            self.assertIn("reply+'-PAIRGAP317-RESULT1'", s)
            self.assertIn("known('PAIRGAP317-RESULT1',event)", s)
            self.assertIn("('a52', 'A', None)" if leg == "A" else "('b63', 'B', 'a52')", s)
            self.assertIn("assert generation!=get(p/'a51/binding.json')", s)
            self.assertNotIn("b62/binding.json", s)
            self.assertIn("slot285['service_available'] and slot285['slot_released']", s)
            if leg == "B":
                self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", s)
                self.assertIn("prior['config_origin']==origin259", s)
            with self.assertRaises(ValueError):
                pair318.adapt(s, leg, self.new, pin)
            old = (self.base / leg / "build81.py").read_text().splitlines()
            new = (self.new / leg / "build81.py").read_text().splitlines()
            self.assertEqual(len(old), len(new))
            self.assertEqual([x.split("=")[0] for x, y in zip(old, new) if x != y], ["ORIGIN259"])
            steps = literal(self.new, leg, "FILES259")["release/steps.inc"]
            sample = "entry308=[70,0,71]\n" + steps[steps.index("def sample306("):steps.index("elif step=='recall':")]
            for age in (5_999_999_999, 6_000_000_000, 8_317_097_084):
                with tempfile.TemporaryDirectory() as d:
                    test_clock306.Bundle.mock_launch(self, Path(d), sample, age)

    def test_closed_origin(self):
        # Reproduce cfg_new on the A51 snapshot. No live peer calls or operator imports.
        last = self.last
        bind = read(last / "binding.json")
        self.assertEqual(digest(last / "retire/verify.json"), pair318.ORIGIN)
        self.assertEqual(digest(last / "release.sha256"), bind["version"])
        for line in (last / "release.sha256").read_text().splitlines():
            pin, name = line.split("  ")
            self.assertEqual(digest(last / name), pin)
        operator = self.operator.read_text()
        session._pin(operator, session.OPERATOR_SHA256)
        source = (self.new / "A/session81.py").read_text()
        cfg = configuration(last)

        def release(path):
            self.assertEqual(path, last)
            return bind, None, SimpleNamespace(cfg=cfg), None

        env = dict(get=read, sha=digest, new_open=lambda: last, load_release=release, p=last.parent)
        exec(definitions(operator, {"fresh_cfg"}), env)
        exec(definitions(source, {"cfg_new", "recovered81"}), env)
        fresh = env["cfg_new"](last)
        for leg in ("A", "B"):
            self.assertTrue(fresh == literal(self.new, leg, "ORIGIN259"))
            self.assertFalse(fresh == literal(self.base, leg, "ORIGIN259"))
        intent = last / "retire/slot.intent.json"
        env["get"] = lambda path: read(path) | {"return_check": "0"*64} if path == intent else read(path)
        with self.assertRaises(AssertionError):
            env["cfg_new"](last)
