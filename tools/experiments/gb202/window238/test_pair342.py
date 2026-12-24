# SPDX-License-Identifier: MIT
"""Offline verification of closed inputs and fresh template guards. No operator."""
import ast
from copy import deepcopy
import os
from pathlib import Path
import re
import sys
from hashlib import sha256
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import pair342, session
from tools.experiments.gb202.window238.test_interval304 import configuration, digest, read
from tools.experiments.gb202.window238.test_interval312 import definitions
from tools.experiments.gb202.window238.test_pair318 import literal

INPUTS = ("KIT329", "B64", "OPERATOR")


class Guards(unittest.TestCase):
    def test_require_exact_template(self):
        for leg in "AB":
            with self.assertRaises(ValueError):
                pair342.adapt("stale", leg, "/astra-scale26-pair342", "a"*64)
            with self.assertRaises(ValueError):
                pair342.builder("stale", leg, {}, "")


@unittest.skipUnless(all("WINDOW238_"+name in os.environ for name in INPUTS), "private templates")
class Offline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.last, op = [Path(os.environ["WINDOW238_"+n]) for n in INPUTS]
        cls.operator = op.read_text()
        session._pin(cls.operator, session.OPERATOR_SHA256)
        manifest = cls.base / "SHA256SUMS"
        if digest(manifest) != pair342.BASE:
            raise ValueError("unexpected template inventory")
        for line in manifest.read_text().splitlines():
            pin, name = line.split("  ")
            if digest(cls.base / name) != pin:
                raise ValueError("unexpected template content")
        cls.target = cls.base.parent / "astra-scale26-pair342"
        cls.reader = (cls.last / "worker-preserved/worker25/fleet_drain.py").read_text()

    def compare_template(self, fresh, leg):
        build, caller = [(self.base / leg / name).read_text() for name in ("build81.py", "session81.py")]
        old = literal(self.base, leg, "ORIGIN259")
        with self.assertRaises(ValueError):
            pair342.builder(build, leg, old, self.reader)
        updated = pair342.builder(build, leg, fresh, self.reader)
        builder_sha = sha256(updated.encode()).hexdigest()
        source = pair342.adapt(caller, leg, self.target, builder_sha)
        files = {node.targets[0].id: ast.literal_eval(node.value) for node in ast.parse(updated).body
                 if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in
                 ("ORIGIN259", "FILES259")}
        self.assertTrue(files["ORIGIN259"] == fresh)
        after = files["FILES259"]
        before = literal(self.base, leg, "FILES259")
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual([k for k in before if before[k] != after[k]], ["release/worker25.py"] if leg == "B" else [])
        for old_sha in pair342.BUILDERS.values():
            with self.assertRaises(ValueError):
                pair342.adapt(caller, leg, self.target, old_sha)
        self.assertIn("eid=event+'-PAIR342'", source)
        self.assertIn("known('FIT340-RESULT1',event)", source)
        self.assertIn("reply+'-FIT340-RESULT1'", source)
        self.assertIn("('a54', 'A', None)" if leg == "A" else "('b65', 'B', 'a54')", source)
        for name in ("a52", "b63", "a53", "b64"):
            self.assertIn(f"assert generation!=get(p/'{name}/binding.json')", source)
        if leg == "B":
            self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", source)
            self.assertIn("assert prior['config_origin']==origin259", source)
            self.assertIn("sha(f/'release/worker25.py')==" + repr(pair342.WORKER), source)
            self.assertEqual(sha256(after["release/worker25.py"].encode()).hexdigest(), pair342.WORKER)
            with self.assertRaises(ValueError):
                pair342.builder(build, leg, fresh, self.reader+" ")
        return source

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
            self.assertIn(manifest, [p / "preserved.sha256" for p in (last, last.parent / "a53")])
            for line in manifest.read_text().splitlines():
                pin, name = line.split("  ")
                path = manifest.parent / name
                self.assertEqual(path.resolve().parent, manifest.parent / "preserved")
                self.assertEqual(digest(path), pin)

        env = dict(get=read, sha=digest, p=last.parent, new_open=lambda: last, load_release=release,
                   event=bind["event"], msgHash=bind["authority"], confirm=confirm,
                   ledger=last.parents[3] / "ledger.jsonl", re=re)
        caller = (self.base / "A/session81.py").read_text()
        src = pair342.adapt(caller, "A", self.target, "1"*64)
        exec(definitions(self.operator, {"fresh_cfg"}), env)
        exec(definitions(src, {"_pair_link", "_pair_read", "_pair_reference", "cfg_new",
                               "recovered81", "_prior281", "_expiry281"}), env)
        # Extract just the read-only preparation prefix through the prior interval.
        node, = (n for n in ast.parse(src).body if getattr(n, "name", "") == "prepare")
        prefix = src.splitlines()[node.lineno:]
        prefix = prefix[:prefix.index(" _prior281(last,fresh)") + 1]
        exec("def check(name='a54',leg='A',ref=None):\n" + "\n".join(prefix) + "\n return fresh", env)
        fresh = env["check"]()
        for leg in "AB":
            actual = self.compare_template(fresh, leg)
            if leg == "A":
                self.assertTrue(actual.split(" builder=v81/")[0] == src.split(" builder=v81/")[0])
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
