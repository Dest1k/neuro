# SPDX-License-Identifier: MIT
"""Run the actual patched caller with local fixtures. Never import an operation."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Lock
from types import ModuleType
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bind390
from test_reconcile379 import functions, pinned


@unittest.skipUnless(os.getenv("NEURO_SCALE26"), "supply closed SCALE26 archive")
class Bind(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["NEURO_SCALE26"])
        release = root / "a54/release"
        src = pinned(release, "job.py",
                     "d2873263344b8c41784e16b811746046cd7a902f8472c99a66b7dc7d4dd23343")
        edit = pinned(root, "reconcile379/operation.patch",
                      "5a0ce0aec8c95833de3b2584e396fb3fc80dc16ec38486bd8f72df2c4f0aeecd")
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "job.py"
            target.write_bytes(src)
            subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-p1"],
                           cwd=work, input=edit, capture_output=True, check=True)
            cls.source = target.read_text()
        if sha256(cls.source.encode()).hexdigest() != "21304e7b47dc5c9703ec2af6d2ced6fccdd65e43be1be2e22d4bf6144ed2cf62":
            raise ValueError("unexpected patched source")
        cls.archive = (root / "reconcile379/reconcile379.json").read_bytes()
        cls.job = bind390.integrate(cls.source, cls.archive)
        cls.seed = json.loads(cls.archive)["data"]["after"][0]
        tree = ast.parse(cls.job)
        cls.expected, = [ast.literal_eval(n.value) for n in tree.body
                         if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "expected"]
        trial, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "trial"]
        start, = [n for n in ast.walk(trial) if isinstance(n, ast.Try)
                  and any(ast.unparse(i) == "rec('intent')" for i in n.body)]
        i = next(i for i, n in enumerate(start.body) if ast.unparse(n) == "rec('intent')")
        cls.call = compile(ast.Module(start.body[i-1:i+2], []), "<caller>", "exec")
        cls.modules = {}
        for name, digest in (
            ("gateway_witness3", "9c5736d2a7e3c81cd0b60af8c38db377db22165f6e5e381d522ab834e6ab28ab"),
            ("control_witness", "328fa3d09e1ce81c579f81c87fb63c743d0a3f3f5c6af20977b0513de52c67d4"),
            ("phases", "27d99398aab326379b923983e180fd7f0bedcd1a3d3edaf7fa9a9a08b4a75d3a")):
            mod = ModuleType(name)
            with patch.dict(sys.modules, cls.modules):
                exec(pinned(release, name+".py", digest), vars(mod))
            cls.modules[name] = mod

    def exercise(self, *, change=None, paired=True, active=False, pressure=False, floor_count=3):
        t = self.seed["at"]
        base = dict(self.seed, active=0, completed=self.seed["completed"]+1)
        samples = []
        for i in (10, 20, 50, 70):
            row = dict(base, at=t+i)
            if i == change:
                row.update(unknown=5, admitted=base["admitted"]+1)
            if i == 70:
                row.update(interval=[t+60, t+1000], revision=row["revision"]+1)
            elif active:
                row = dict(self.seed, at=t+i)
            samples.append((row, t+i-1, t+i+1))
        topology = dict(public=dict(listeners=1, other_owner=False, backlog=0, established=0,
                                    transition=0, tx=0, rx=0, detached_tx=0, owned_tx=0),
                        direct=dict(owners=paired, pairs="paired" if paired else "unmatched",
                                    transition=0, tx=0, rx=0))
        intent = []
        metrics = iter([dict(ok=True, begin=t+24, end=t+26, data=topology),
                        dict(ok=True, begin=t+30, end=t+35, data=dict(running=int(pressure), waiting=0))])
        plan = self.modules["control_witness"].CohortPlan([
            dict(rid="1"*32, body_sha256="0"*64, prompt_tokens=371, completion_tokens=192,
                 assignment_match=True, answer_correct=True)])
        state = dict(expected=deepcopy(self.expected), history=[self.expected["last_seen"]], frozen=plan,
                     re=re, _claim379=Lock(),
                     rec=intent.append, preparatory_read26=lambda: samples.pop(0),
                     read3=lambda *_: samples.pop(0), measured=lambda *_: next(metrics),
                     paths=None, engine_counts=None, require_site379=lambda: (None,)*5,
                     watchdog=lambda: None, guard_check252=lambda: "checked", early58=lambda _: None,
                     timing=iter(t+i for i in (18, 22, 48, 52, 53, 54)).__next__)
        if floor_count != 3:
            floor = state["expected"]["floor"]
            floor.update(unknown=floor_count, completed=floor["admitted"]-floor_count)
            state["expected"]["reconciled"] = (floor["pid"], floor["generation"], floor["at"], floor_count)
        functions(state, self.job, {"forward", "require379", "open379", "continuity379", "decision379",
                                    "enter379", "history390", "check_open"})
        with patch.dict(sys.modules, self.modules):
            exec(self.call, state)
            self.assertEqual(intent, ["intent"])
            proof = state["observation379"]["assessment"]
            self.assertEqual(proof["history_unknown"], [3, 4])
            self.assertEqual(proof["past_delivery"], "unknown")
            self.assertFalse(proof["grant"])
            self.assertEqual(proof["key"][2:], [t+50, 4])
            self.assertFalse(state["ch"]._public)
            self.assertEqual(state["expected"]["floor"], self.expected["floor"])
            with self.assertRaises(ValueError):
                state["enter379"](state["history"], plan)
            return state["ch"].step(lease=(t+60, t+1000))

    def test_only_new_clear_bracket_can_bind(self):
        self.assertEqual(self.exercise(), "idle")
        for reason in (dict(active=True), dict(paired=False), dict(pressure=True), dict(floor_count=2)):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                self.exercise(**reason)

    def test_new_unknown_at_any_boundary(self):
        for point in (10, 20, 50, 70):
            with self.subTest(point=point), self.assertRaises(ValueError):
                self.exercise(change=point)

    def test_stage_has_no_release_import(self):
        imports = [n.module for n in ast.parse(self.job).body if isinstance(n, ast.ImportFrom)]
        self.assertNotIn("gateway_witness3", imports)

    def test_reject_substitution(self):
        with self.assertRaises(ValueError):
            bind390.integrate(self.source, self.archive+b" ")
        with self.assertRaises(ValueError):
            bind390.integrate(self.source.replace("prior_continuity", "changed"), self.archive)


if __name__ == "__main__":
    unittest.main()
