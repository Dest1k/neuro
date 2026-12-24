# SPDX-License-Identifier: MIT
"""Offline clock selection from the closed A51, B61 and A50. No transport."""
import ast
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import interval312, session
from tools.experiments.gb202.window238.test_interval304 import configuration, digest, read


def definitions(source, names):
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(nodes) != len(names):
        raise ValueError("unexpected template")
    return compile(ast.Module(nodes, []), "<clock replay>", "exec")


class Reject(unittest.TestCase):
    def test_no_guessing_from_names(self):
        env = dict(sha=lambda _: "0"*64)
        exec(definitions(Path(interval312.__file__).read_text(), {"_interval_source312"}), env)
        for folder in ("b61", "a50", "a51", "a52"):
            with self.assertRaises(ValueError):
                env["_interval_source312"](Path(folder), {})
        with self.assertRaises(ValueError):
            interval312.adapt("unrelated template")


@unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT310", "A51", "OPERATOR")),
                     "private sources and return")
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        last = Path(os.environ["WINDOW238_A51"])
        original = (Path(os.environ["WINDOW238_KIT310"]) / "A/session81.py").read_text()
        updated = interval312.adapt(original)
        if updated.split("def _open281(")[1] != original.split("def _open281(")[1]:
            raise ValueError("live checks changed")
        operator = Path(os.environ["WINDOW238_OPERATOR"]).read_text()
        session._pin(operator, session.OPERATOR_SHA256)
        bind = read(last / "binding.json")
        source = last.parent / "a50"

        def confirm(manifest):
            if manifest != source / "preserved.sha256":
                raise ValueError("wrong source")
            for line in manifest.read_text().splitlines():
                pin, name = line.split("  ")
                p = manifest.parent / name
                if p.resolve().parent != source / "preserved" or digest(p) != pin:
                    raise ValueError("inventory mismatch")

        env = dict(get=read, sha=digest, confirm=confirm, msgHash=bind["authority"],
                   event=bind["event"], ledger=last.parents[3] / "ledger.jsonl")
        exec(definitions(operator, {"fresh_cfg"}), env)
        exec(definitions(updated, {"recovered81", "_pair_read", "_interval_source310",
                                   "_interval_source312", "_expiry281", "_remaining281",
                                   "_prior281", "_calendar281"}), env)
        cfg = configuration(last)
        ret = read(last / "retire/verify.json")["data"]
        rest = dict(gate=cfg["floor"], stock=cfg["stock"], birth=cfg["birth"],
                    miner=cfg["miner"], group=cfg["group_end"])
        cls.cfg = env["recovered81"](last, ret, ret["final"], rest, cfg)
        cls.last, cls.env = last, env

    def test_last_actual_expiry_and_fresh_calendar(self):
        cfg = deepcopy(self.cfg)
        self.assertEqual(self.env["_interval_source312"](self.last, cfg), self.last.parent / "a50")
        expiry = self.env["_prior281"](self.last, cfg)
        self.assertEqual(expiry, read(self.last / "no-window.json")["previous_expiry"])
        self.assertEqual(cfg, self.cfg)
        self.assertEqual(cfg["last_seen"]["at"], read(self.last / "retire/verify.json")["data"]["final"]["at"])
        now = cfg["last_seen"]["at"] + 1
        future = dict(boot=cfg["boot"], instance=cfg["instance"], begin=now, end=now+1)
        self.env["_calendar281"](self.last, cfg, future)
        for bad in (read(self.last / "issue/calendar.json")["data"],
                    future | dict(boot="stale"), future | dict(instance="changed")):
            with self.assertRaises(ValueError):
                self.env["_calendar281"](self.last, cfg, bad)

    def test_stale_config(self):
        for cfg in (configuration(self.last), self.cfg | dict(PROXY=-1),
                    self.cfg | dict(APPGEN="wrong"), self.cfg | dict(floor={"revision": -1})):
            with self.assertRaises(ValueError):
                self.env["_prior281"](self.last, cfg)

    def test_broken_link(self):
        for name in ("closed.json", "issued.json", "binding.json", "no-window.json",
                     "retire/slot.closed.json", "retire/verify.json",
                     "../b61/worker-closed.json", "../b61/closed.json", "../b61/issued.json",
                     "../b61/binding.json", "../b61/no-window.json", "../b61/retire/verify.json",
                     "../a50/closed.json", "../a50/success-evidence.json",
                     "../a50/retire/verify.json", "../a50/preserved/baseline.json"):
            broken = (self.last / name).resolve()
            self.env["sha"] = lambda path: "0"*64 if path.resolve() == broken else digest(path)
            try:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    self.env["_prior281"](self.last, self.cfg)
            finally:
                self.env["sha"] = digest
