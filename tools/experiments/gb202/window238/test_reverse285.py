# SPDX-License-Identifier: MIT
"""Exercise AB origin, immutable service shape and session edits entirely offline."""
import ast
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools.experiments.gb202.window238 import builder259, reverse285, session, site252
from test_site252 import synthetic, JOB, literal


class Crossover(unittest.TestCase):
    def setUp(self):
        origin, first, second, worker, control = synthetic()
        self.o, self.c, self.w = origin, control, worker
        self.a = builder259.initial_a(origin, first["physical_uuids"], first["generation252"])
        self.b = dict(second, uuid=second["physical_uuids"][0], worker_generation=second["generation252"])

    def test_control_first(self):
        for prev, current, files in ((None, self.a, self.c), (self.a, self.b, self.w)):
            out = site252._rebind_job(files, current, origin=self.o, previous=prev, order="AB")
            self.assertEqual(literal(out[JOB], "expected"), current)
            for order in ["BA", "A", "BB", None]:
                with self.assertRaises(ValueError):
                    site252._rebind_job(files, current, origin=self.o, previous=prev, order=order)

    def test_stale_return_or_reused_generation(self):
        b, a = self.b, self.a
        for bad in (dict(b, worker_generation=a["generation252"]),
                    dict(b, worker_generation=a["generation252"], generation252=a["generation252"]),
                    dict(b, floor=a["floor"]), dict(b, stock=1), dict(b, uuid="unrelated"),
                    dict(b, last_seen=dict(b["last_seen"], revision=b["floor"]["revision"]+1))):
            with self.assertRaises(ValueError):
                site252._rebind_job(self.w, bad, origin=self.o, previous=a, order="AB")
        for bad in [None, dict(a, uuid=b["uuid"]), dict(a, miner=a["miner"]+1)]:
            with self.assertRaises(ValueError):
                site252._rebind_job(self.w, b, origin=self.o, previous=bad, order="AB")

    def test_recovery_binds_fresh_worker(self):
        verified = dict(http=[200,200,401], final={"open":True}, released=True, ok=True,
                        protections=True, missing=True, independent=True)
        a = deepcopy(self.a)
        def recover(folder, record, last, restored, previous):
            previous["services"].clear()
            return {k:v for k,v in self.b.items() if k in self.o}
        def after(v):
            return builder259.after_a(self.a, self.b["generation252"], folder=None,
                                      verified=v, restored=None, recovered81=recover)
        self.assertEqual(after(verified), self.b)
        self.assertEqual(a, self.a)
        for key in ["released","ok","protections","missing","independent"]:
            with self.assertRaises(ValueError):
                after(dict(verified, **{key:False}))
        with self.assertRaises(ValueError):
            after(dict(verified, final={"open":False}))
        with self.assertRaises(ValueError):
            builder259.initial_a(a, a["physical_uuids"], "3"*32)

    @unittest.skipUnless(os.getenv("WINDOW238_KIT283") and os.getenv("WINDOW238_OPERATOR"),
                         "sealed operator sources required")
    def test_pinned_sessions(self):
        old = Path(os.environ["WINDOW238_KIT283"])
        kit = old.with_name("astra-scale26-pair285")
        operator = Path(os.environ["WINDOW238_OPERATOR"]).read_text()
        session._pin(operator, session.OPERATOR_SHA256)
        for leg, name, ref in [("A", "a45", None), ("B", "b54", "a45")]:
            src = (old / leg / "session81.py").read_text()
            with self.assertRaises(ValueError):
                reverse285.adapt(src+" ",leg,kit,"9"*64)
            with self.assertRaises(ValueError):
                reverse285.adapt(src,leg,old,"9"*64)
            text = reverse285.adapt(src,leg,kit,"9"*64)
            self.assertIn(f"(name,leg,ref)=={(name,leg,ref)!r}", text)
            self.assertIn("known('PAIR283-RESULT1',event)", text)
            self.assertIn("eid=event+'-PAIR285'", text)
            self.assertNotIn("def _prebody281", text)
            self.assertIn(f"assert name=={name!r}\n _open281(p/name)\n fd=lock()", text)
            self.assertIn("_pair_link(last,get(last/'binding.json'),p/'b53')" if leg=="A"
                          else "assert ref=='a45' and name=='b54'", text)
            keys = ("new_open","_pair_read","_pair_reference","review26","_open281",
                    "_calendar281","_pair_link","_pair_compare","_remaining281")
            def nodes(s):
                return {n.name:ast.dump(n) for n in ast.parse(s).body
                        if isinstance(n,ast.FunctionDef) and n.name in keys}
            self.assertEqual(set(nodes(text)),set(keys))
            self.assertEqual(nodes(src),nodes(text))
            program = session._assemble_verified(text, operator)
            self.assertEqual(session._assemble_verified(src, operator),program)
            self.assertLess(program.index("_calendar281(last,b.cfg,calendar)"),
                            program.index("save(folder/'intent.json'"))
            self.assertIn("_pair_link(folder,bind,last)",program)
