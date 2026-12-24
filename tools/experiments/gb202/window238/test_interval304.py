# SPDX-License-Identifier: MIT
"""Replay the clock selection only. No operator control code is run."""
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import interval281, interval304


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def configuration(last):
    code = ast.parse((last / "release/job.py").read_text())
    cfg, = (ast.literal_eval(node.value) for node in code.body if isinstance(node, ast.Assign)
            and getattr(node.targets[0], "id", None) == "expected")
    return cfg


class Interval304(unittest.TestCase):
    def test_normal_path_and_missing_proof(self):
        for close in ({}, {"no_window": False}):
            with patch.object(interval304, "get", return_value=close, create=True):
                self.assertEqual(interval304._interval_source304(Path("a49"), {}), Path("a49"))
        with patch.object(interval304, "get", return_value={"no_window": True}, create=True), \
                patch.object(interval304, "sha", return_value="0"*64, create=True):
            for name in ("b60", "b61"):
                with self.assertRaises(ValueError):
                    interval304._interval_source304(Path(name), {})

    @unittest.skipUnless("WINDOW238_KIT304" in os.environ, "private source")
    def test_patch_scope(self):
        for leg in ("A", "B"):
            source = (Path(os.environ["WINDOW238_KIT304"]) / leg / "session81.py").read_text()
            updated = interval304.adapt(source)
            self.assertEqual(updated.count("expiry = _prior281(last, cfg)"), 2)
            self.assertEqual(updated.count("last = _interval_source304(last, cfg)"), 1)
            self.assertEqual(updated.split("def _open281(")[1], source.split("def _open281(")[1])
            with self.assertRaises(ValueError):
                interval304.adapt(updated)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("B60", "KIT304")),
                         "private archive and source")
    def test_calendar_from_real_session(self):
        # Compile only archive readers and clock predicates. No calls to the operator.
        last = Path(os.environ["WINDOW238_B60"])
        source = (Path(os.environ["WINDOW238_KIT304"]) / "A/session81.py").read_text()
        parsed = ast.parse(interval304.adapt(source))
        names = {"_pair_read", "_interval_source304", "_expiry281", "_remaining281",
                 "_prior281", "_calendar281"}
        nodes = [f for f in parsed.body if isinstance(f, ast.FunctionDef) and f.name in names]
        self.assertEqual(len(nodes), len(names))
        bind = read(last / "binding.json")
        control = last.parent / "a49"

        def confirm(manifest):
            self.assertEqual(manifest, control / "preserved.sha256")
            for line in manifest.read_text().splitlines():
                expected, name = line.split("  ")
                path = manifest.parent / name
                self.assertEqual(path.resolve().parent, control / "preserved")
                self.assertEqual(digest(path), expected)

        env = dict(get=read, sha=digest, confirm=confirm, msgHash=bind["authority"],
                   event=bind["event"], ledger=last.parents[3] / "ledger.jsonl")
        exec(compile(ast.Module(nodes, []), "<offline clock>", "exec"), env)
        cfg = configuration(last)
        expiry = env["_prior281"](last, cfg)
        self.assertEqual(expiry, read(last / "no-window.json")["previous_expiry"])
        # Exercise the actual predicate on either side of the control deadline.
        self.assertLess(cfg["last_seen"]["at"], expiry)
        for offset in (-1, 0, 1):
            sample = dict(boot=cfg["boot"], instance=cfg["instance"],
                          begin=expiry+offset, end=expiry+offset+2)
            if offset < 0:
                with self.assertRaises(ValueError):
                    env["_calendar281"](last, cfg, sample)
            else:
                env["_calendar281"](last, cfg, sample)

    @unittest.skipUnless("WINDOW238_B60" in os.environ, "private evidence")
    def test_verified_interval(self):
        last = Path(os.environ["WINDOW238_B60"])
        parent = last.parent / "a49"
        cfg = configuration(last)
        rows = read(last / "no-window.json")
        self.assertEqual(rows["age_at_last_gate_ns"], 7_980_035_271)
        self.assertEqual(rows["age_at_record_ns"], 8_068_307_531)
        self.assertGreater(rows["age_at_last_gate_ns"], rows["ready_limit_ns"])
        self.assertEqual((rows["delivery"], rows["model_requests"]), (0, 0))
        self.assertIs(rows["delivery_unknown"], False)
        self.assertIs(rows["hardware_trial"], False)
        self.assertIs(rows["no_window"], True)
        with patch.dict(vars(interval304), get=read, sha=digest, _expiry281=interval281._expiry281):
            pick = interval304._interval_source304
            def missing_worker(path):
                if path.name == "worker-closed.json":
                    raise FileNotFoundError
                return read(path)
            with patch.object(interval304, "get", side_effect=missing_worker):
                with self.assertRaises(FileNotFoundError):
                    pick(last, cfg)
            self.assertEqual(pick(last, cfg), parent)
            self.assertEqual(rows["previous_expiry"],
                             interval281._expiry281(read(parent / "preserved/baseline.json")["row"], cfg))
            for change in ({"APPGEN": "alien"}, {"PROXY": -1},
                           {"floor": dict(cfg["floor"], revision=37)}):
                with self.assertRaises(ValueError):
                    pick(last, dict(cfg, **change))
            for name in ("closed.json", "no-window.json", "issued.json", "binding.json",
                         "../a49/closed.json", "../a49/success-evidence.json",
                         "../a49/retire/verify.json", "../a49/preserved/baseline.json"):
                bad = (last / name).resolve()
                with self.subTest(name=name), patch.object(interval304, "sha",
                        side_effect=lambda f: "0"*64 if f.resolve() == bad else digest(f)):
                    with self.assertRaises(ValueError):
                        pick(last, cfg)
            for change in ({"remaining": 1}, {"worker_restored": False}):
                with patch.object(interval304, "get", side_effect=lambda f: dict(read(f), **change)
                                  if f.name == "worker-closed.json" else read(f)):
                    with self.assertRaises(ValueError):
                        pick(last, cfg)
