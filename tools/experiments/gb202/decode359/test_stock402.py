# SPDX-License-Identifier: MIT
"""Replay Q/OBS with NEURO_STOCK_SOURCE and python3 -IBS test_stock402.py."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


def fixture(root, work):
    def checked(name, expected):
        source = (root / name).read_bytes()
        if sha256(source).hexdigest() != expected:
            raise ValueError(f"unexpected source {name}")
        return source

    window = checked("sol-pair-20261218/pairwindow.py",
                     "e36c057ab03e5dfe64dd493135d515c1019b75b239ed6dfb63b6c688f73d28de")
    guard = checked("sol-window-20261218/rollback/pin_guard.py",
                    "e43219ecbb55193abe89d0b9af116fb2682ac28b86c9356fe0c84319937af434")
    src = checked("sol-rollback-20261217-r3/sim.py",
                  "4a95f1f0c2c95b282068a40e47a269a6f8cd549b2bb4dcc7f96543f6af639311").decode()
    (work / "window.py").write_bytes(window)
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "window.py"],
                   cwd=work, input=Path(__file__).with_name("stock402.patch").read_bytes(),
                   check=True, capture_output=True)
    (work / "pin_guard.py").write_bytes(guard)
    # Keep the original doubles. Replace only the inventory and gate setup.
    setup = '''        for k in ("Q", "OBS"):
            live = k == "Q"
            cid, image = digest(k), "sha256:"+digest("r43")
            spec = [[{"Source": "/fixture/"+k}], ["/fixture/serve"], [k], [{"Count": 4}], "host"]
            self.pins[k] = Pin(cid, image, digest(spec))
            self.rows[cid] = [cid, "/"+(ROLE if live else parked(k)), image, False, "no",
                              "running" if live else "created", live, False, False, False, 0, *spec]
        with store.lock():
            g = store.write(None, Gate(self.pins["Q"], seq=56))
            store.write(g, Gate(g.pin, "service", self.inv))

'''
    (work / "sim.py").write_text(src[:src.index('        for k in "ABC":')] + setup
                                 + src[src.index("    def cid("):])
    with patch.dict(sys.modules), patch.object(sys, "path", [str(work), *sys.path]):
        for name in ("pin_guard", "window", "sim"):
            sys.modules.pop(name, None)
        import pin_guard
        import sim
        import window
        return pin_guard, sim, window


@unittest.skipUnless(os.getenv("NEURO_STOCK_SOURCE"), "supply the checked switch archive")
class Stock402(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not __debug__:
            raise RuntimeError("the simulator requires assertions")
        with tempfile.TemporaryDirectory() as work:
            cls.pg, cls.sim, cls.window = fixture(Path(os.environ["NEURO_STOCK_SOURCE"]), Path(work))

    def setUp(self):
        store = self.pg.Store(self.enterContext(tempfile.TemporaryDirectory()))
        io = self.io = self.sim.Sim(store)
        self.q = io.pins["Q"]
        self.initial = self.pg.Gate(self.q, "service", io.inv, seq=57)
        self.assertEqual(store.read(), self.initial)
        self.w = self.sim.Window(store, io, io.pins, io.t + 100, baseline=self.q, reserve=70)

    def commit_q(self, proof):
        io = self.io
        self.assertEqual(proof["id"], self.q.cid)
        self.w.commit("Q", proof)
        g = io.store.read()
        self.assertEqual((g.pin, g.mode, g.owner, io.policy), (self.q, "service", io.inv, "always"))
        self.assertEqual(io.counts(), {"stop": 2, "rename": 4, "start": 2})
        self.assertEqual([a[1] for a in io.actions if a[0] == "start"], [io.cid("OBS"), self.q.cid])
        self.w.inventory("Q", True)

    def test_round_trip(self):
        proof = self.w.switch("Q", "OBS", 29)
        g = self.io.store.read()
        self.assertEqual((g.pin, g.mode), (self.io.pins["OBS"], "spent"))
        with self.assertRaises(self.pg.Refused):
            self.w.commit("OBS", proof)
        self.assertEqual(self.io.store.read(), g)
        self.assertEqual(self.io.policy, "no")
        self.commit_q(self.w.switch("OBS", "Q", 0))

    def test_return_from_hold(self):
        self.w.switch("Q", "OBS", 10)
        self.w.rehold()
        self.assertTrue(self.io.store.read().hold_proof)
        self.io.t += 30  # Recovery can use the reserved interval.
        self.commit_q(self.w.return_from_hold("OBS"))

    def test_lost_q_reply(self):
        self.w.switch("Q", "OBS", 10)
        self.io.inject("before:accept", TimeoutError())
        with self.assertRaises(TimeoutError):
            self.w.switch("OBS", "Q", 0)
        self.w.inventory("Q", True)
        self.assertEqual(self.io.store.read().mode, "spent")
        self.assertEqual(self.io.counts()["stop"], 2)

    def test_pending_observer_is_not_a_confirmed_start(self):
        io = self.io
        io.inject("after:start-model", TimeoutError())
        with self.assertRaises(self.window.Halt) as halted:
            self.w.switch("Q", "OBS", 10)
        self.assertFalse(halted.exception.held)
        self.assertEqual(io.store.read().mode, "pending")
        actions = io.actions.copy()
        with self.assertRaises(self.pg.Refused):
            self.w.rehold()
        self.assertEqual(io.actions, actions)
        self.assertEqual(io.calls.count("before:start-model"), 1)
        self.assertEqual(io.calls.count("before:stop-model"), 1)

    def test_foreign_parked_slot(self):
        self.io.foreign(self.sim.parked("Q"))
        with self.assertRaises(self.pg.Refused):
            self.w.switch("Q", "OBS", 10)
        self.assertEqual(self.io.actions, [])
        self.assertEqual(self.io.store.read(), self.initial)

    def test_insufficient_budget(self):
        for required in (0, 30, 31):
            with self.subTest(required=required), self.assertRaises(self.pg.Refused):
                self.w.switch("Q", "OBS", required)
        self.assertEqual(self.io.store.read(), self.initial)
        self.assertEqual(self.io.actions, [])

    def test_saved_baseline(self):
        io = self.io
        wrong = replace(self.q, spec=self.pg.digest("different spec"))
        with self.assertRaises(self.pg.Refused):
            self.sim.Window(io.store, io, io.pins, io.t + 100, baseline=wrong, reserve=70)
        self.assertEqual(io.store.read(), self.initial)
        self.assertEqual(io.actions, [])


if __name__ == "__main__":
    unittest.main()
