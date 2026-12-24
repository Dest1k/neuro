# SPDX-License-Identifier: MIT
"""Replay archived adapter methods without importing site modules."""
import ast
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock402


@unittest.skipUnless(os.getenv("NEURO_STOCK_SOURCE"), "supply the checked switch archive")
class Adapter405(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not __debug__:
            raise RuntimeError("the simulator requires assertions")
        archive = Path(os.environ["NEURO_STOCK_SOURCE"])
        source = (archive / "sol-pair-20261218/pairh.py").read_bytes()
        if sha256(source).hexdigest() != "6ec8dd1a976f7483019d5c97870db1b60d2bc26c55e707913919526bcf431237":
            raise ValueError("unexpected site adapter")
        with tempfile.TemporaryDirectory() as work:
            cls.pg, cls.sim, cls.window = test_stock402.fixture(archive, Path(work))
            (Path(work) / "pairh.py").write_bytes(source)
            subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "pairh.py"], cwd=work,
                           input=Path(__file__).with_name("stock405.patch").read_bytes(),
                           check=True, capture_output=True)
            tree = ast.parse((Path(work) / "pairh.py").read_bytes())
        tree.body = [node for node in tree.body if isinstance(node, ast.ClassDef)
                     and node.name in ("Real", "Controlled")]
        cls.code = compile(tree, "pairh.py", "exec")

    def setUp(self):
        store = self.pg.Store(self.enterContext(tempfile.TemporaryDirectory()))
        io = self.io = self.sim.Sim(store)
        self.starts = []

        def observed_start(send, prior):
            self.assertEqual(prior, "")
            reply = send()
            return dict(reply=reply, job=1, inv=io.inv, unit=io.unit, pid=400, result="done")

        def machine():
            return dict(ActiveState=io.unit, InvocationID=io.inv, MainPID=io.facts()["main_pid"],
                        ActiveEnterTimestampMonotonic=10, Restart=io.policy)

        def dispatch(*args):
            self.starts.append(args)
            return io.control("start-model")

        self.env = dict(launch=SimpleNamespace(Host=object), Window=self.window.Window,
                        need=self.pg.require, pins=lambda: io.pins, slots=lambda: io.facts()["slots"],
                        machine=machine, no_tasks=lambda: io.unit == "inactive",
                        check_install=lambda m: None, time=time,
                        ac=SimpleNamespace(cli=SimpleNamespace(call=dispatch)),
                        start_job=SimpleNamespace(observed_start=observed_start),
                        logevent=lambda *args, **kw: None)
        exec(self.code, self.env)
        self.q = io.pins["Q"]
        self.w = self.env["Controlled"](store, io, io.pins, io.t + 100, baseline=self.q, reserve=70)
        io.target, io.baseline = "OBS", self.q
        io.pre_stop = lambda m, g: self.assertEqual(g.owner, io.inv)

    def test_last_slot_for_q(self):
        io = self.io
        self.w.switch("Q", "OBS", 10)
        io.target = "Q"
        self.w.rehold()
        io.burst = [io.t] * 3
        self.assertEqual(io.facts()["slots"], 1)
        original = io.control
        self.env["ac"].cli.call = lambda *args: self.starts.append(args) or original("start-model")
        io.control = lambda cmd: (self.env["Real"].control(io, cmd)
                                  if cmd == "start-model" else original(cmd))
        proof = self.w.return_from_hold("OBS")
        self.w.commit("Q", proof)
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(io.store.read().pin, self.q)
        self.assertEqual(io.policy, "always")

    def test_obs_cannot_use_last_slot(self):
        io = self.io
        io.burst = [io.t] * 3
        with self.assertRaises(self.pg.Refused):
            self.w.switch("Q", "OBS", 10)
        self.assertFalse(io.actions)
        # Dispatch may have less headroom than the earlier pre-stop check.
        io.burst.clear()
        io.inject("before:start-model", self.sim.Crash())
        with self.assertRaises(self.sim.Crash):
            self.w.switch("Q", "OBS", 10)
        pending = io.store.read()
        self.assertEqual((pending.mode, pending.pin), ("pending", io.pins["OBS"]))
        io.burst = [io.t] * 3
        with self.assertRaisesRegex(self.pg.Refused, "no reserve"):
            self.env["Real"].control(io, "start-model")
        self.assertFalse(self.starts)
        self.assertEqual(io.store.read(), pending)

    def test_running_q_has_no_trial_ticket(self):
        io = self.io
        self.env["Real"].pre_stop(io, self.env["machine"](), io.store.read())
        self.assertFalse(io.actions)

    def test_preserve_pending(self):
        io = self.io
        io.inject("after:start-model", TimeoutError())
        with self.assertRaises(self.window.Halt):
            self.w.switch("Q", "OBS", 10)
        before = io.store.read()
        self.assertEqual(before.mode, "pending")
        io.target = "Q"
        with self.assertRaises(self.pg.Refused):
            self.w.rehold()
        self.assertEqual(io.store.read(), before)
        self.assertEqual(io.calls.count("before:start-model"), 1)
        self.assertEqual(io.calls.count("before:stop-model"), 1)

    def test_target_drift(self):
        self.io.target = "Q"
        with self.assertRaises(self.pg.Refused):
            self.w.switch("Q", "OBS", 10)
        self.assertFalse(self.io.actions)


if __name__ == "__main__":
    unittest.main()
