# SPDX-License-Identifier: MIT
"""Offline verification of closed inputs and fresh template guards. No operator."""
import ast
from copy import deepcopy
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import pair329, session, test_clock306
from tools.experiments.gb202.window238.test_interval304 import configuration, digest, read
from tools.experiments.gb202.window238.test_interval312 import definitions
from tools.experiments.gb202.window238.test_pair318 import literal

PIN = "a4852fe7f06001a258cafdf25c290dc79ef667205f5558d579885b92bbcb267b"
INPUTS = ("KIT318", "KIT329", "B63", "OPERATOR")


class SourceChecks(unittest.TestCase):
    def test_require_exact_template(self):
        for leg in ("A", "B"):
            for name in ("pair318", "pair329"):
                with self.assertRaises(ValueError):
                    pair329.adapt("stale", leg, "/astra-scale26-" + name, "a"*64)
            with self.assertRaises(ValueError):
                pair329.builder("stale", leg, {})


@unittest.skipUnless(all("WINDOW238_"+name in os.environ for name in INPUTS), "private templates")
class Offline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.new, cls.last, op = [Path(os.environ["WINDOW238_"+n]) for n in INPUTS]
        cls.operator = op.read_text()
        session._pin(cls.operator, session.OPERATOR_SHA256)
        for folder, expected in ((cls.base, pair329.BASE), (cls.new, PIN)):
            manifest = folder / "SHA256SUMS"
            if digest(manifest) != expected:
                raise ValueError("unexpected template inventory")
            for line in manifest.read_text().splitlines():
                pin, name = line.split("  ")
                if digest(folder / name) != pin:
                    raise ValueError("unexpected template content")

    def test_pipeline(self):
        for leg in "AB":
            with self.subTest(leg=leg):
                fresh = literal(self.new, leg, "ORIGIN259")
                old = (self.base / leg / "build81.py").read_text()
                self.assertTrue(pair329.builder(old, leg, fresh) == (self.new / leg / "build81.py").read_text())
                before, after = [literal(folder, leg, "FILES259") for folder in (self.base, self.new)]
                self.assertEqual(before.keys(), after.keys())
                self.assertEqual([k for k in before if before[k] != after[k]],
                                 ["release/worker25.py"] if leg == "B" else [])
                original = (self.base / leg / "session81.py").read_text()
                s = pair329.adapt(original, leg, self.new, digest(self.new / leg / "build81.py"))
                self.assertTrue(s == (self.new / leg / "session81.py").read_text())
                for old_sha in pair329.BUILDERS.values():
                    with self.assertRaises(ValueError):
                        pair329.adapt(original, leg, self.new, old_sha)
                with self.assertRaises(ValueError):
                    pair329.adapt(s, leg, self.new, "a"*64)
                self.assertIn("eid=event+'-PAIR329'", s)
                self.assertIn("known('MATCH328-RESULT1',event)", s)
                self.assertIn("reply+'-MATCH328-RESULT1'", s)
                self.assertNotIn("_interval_source", s)
                self.assertIn("('a53', 'A', None)" if leg == "A" else "('b64', 'B', 'a53')", s)
                for name in ("a52", "b63"):
                    self.assertIn(f"assert generation!=get(p/'{name}/binding.json')", s)
                if leg == "B":
                    self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", s)
                    self.assertIn("assert prior['config_origin']==origin259", s)
                    self.assertIn("sha(f/'release/worker25.py')==" + repr(pair329.WORKER), s)
                steps = after["release/steps.inc"]
                sample = "entry308=[70,0,71]\n" + steps[steps.index("def sample306("):steps.index("elif step=='recall':")]
                for age in (5_999_999_999, 6_000_000_000, 6_000_000_001):
                    with tempfile.TemporaryDirectory() as d:
                        test_clock306.Bundle.mock_launch(self, Path(d), sample, age)

    def test_return_and_fresh_origin(self):
        last = self.last
        bind = read(last / "binding.json")
        self.assertEqual(digest(last / "release.sha256"), bind["version"])
        for line in (last / "release.sha256").read_text().splitlines():
            pin, name = line.split("  ")
            self.assertEqual(digest(last / name), pin)

        def release(folder):
            self.assertEqual(folder, last)
            return bind, None, SimpleNamespace(cfg=deepcopy(configuration(last))), None

        def confirm(manifest):
            self.assertIn(manifest, [p / "preserved.sha256" for p in (last, last.parent / "a52")])
            for line in manifest.read_text().splitlines():
                pin, name = line.split("  ")
                path = manifest.parent / name
                self.assertEqual(path.resolve().parent, manifest.parent / "preserved")
                self.assertEqual(digest(path), pin)

        env = dict(get=read, sha=digest, p=last.parent, new_open=lambda: last, load_release=release,
                   event=bind["event"], msgHash=bind["authority"], confirm=confirm,
                   ledger=last.parents[3] / "ledger.jsonl", re=re)
        src = (self.new / "A/session81.py").read_text()
        exec(definitions(self.operator, {"fresh_cfg"}), env)
        exec(definitions(src, {"_pair_link", "_pair_read", "_pair_reference", "cfg_new",
                               "recovered81", "_prior281", "_expiry281"}), env)
        # Extract just the read-only preparation prefix through the prior interval.
        node, = (n for n in ast.parse(src).body if getattr(n, "name", "") == "prepare")
        prefix = src.splitlines()[node.lineno:]
        prefix = prefix[:prefix.index(" _prior281(last,fresh)") + 1]
        exec("def check(name='a53',leg='A',ref=None):\n" + "\n".join(prefix) + "\n return fresh", env)
        fresh = env["check"]()
        for leg in "AB":
            self.assertTrue(fresh == literal(self.new, leg, "ORIGIN259"))
        self.assertEqual(env["_prior281"](last, fresh), read(last / "preserved/baseline.json")["row"]["interval"][1])
        for path, key, value in (("worker-closed.json", "worker_restored", False),
                                 ("retire/slot.intent.json", "return_check", "0"*64),
                                 ("retire/slot.closed.json", "remaining", 1),
                                 ("worker-retire/returned.json", "ok", False),
                                 ("binding.json", "pair_proof", "0"*64)):
            with self.subTest(path=path):
                def altered(p):
                    return read(p) | {key: value} if p == last / path else read(p)
                env["get"] = altered
                with self.assertRaises(AssertionError):
                    env["check"]()
