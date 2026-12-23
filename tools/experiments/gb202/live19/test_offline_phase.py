# SPDX-License-Identifier: MIT
"""Exercise the sealed part of the window using the repository Barrier."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from gateway_witness3 import Barrier
from offline_phase import _after_drain, adapt_phases


class OfflinePhase(unittest.TestCase):
    def begin(self):
        history = dict(pid=42, generation="a"*32, revision=2, interval=None,
                       admitted=12, completed=9, unknown=2, refused=5,
                       active=1, pending=1, at=10)
        barrier = Barrier(42, "a"*32, history, 9, 11, reconciled=(42, "a"*32, 10, 2))
        lease = (15, 1000)
        closed = dict(history, revision=3, interval=list(lease), at=20)
        self.assertFalse(barrier.observe(closed, 19, 21, lease))
        idle = dict(closed, active=0, pending=0, completed=10, at=30)
        self.assertTrue(barrier.observe(idle, 29, 31, lease))

        def step(phase, event=None, proof=None, **changes):
            row = dict(idle, at=barrier.end+10)
            row.update(changes)
            return _after_drain(barrier, lease, row, row["at"]-1, row["at"]+1,
                                phase, event, proof)
        return step

    def test_idle_without_credit(self):
        step = self.begin()
        self.assertEqual(step("idle", refused=6), "idle")
        self.assertEqual(step("idle", "settled", True, refused=6), "settled")
        self.assertEqual(step("settled", refused=9), "settled")
        with self.assertRaises(ValueError):
            step("settled", refused=8)

    def test_no_client_or_implicit_settle(self):
        for phase in ("idle", "settled"):
            for event, proof in (("headers", None), ("body", True), ("body", {"hold": True}),
                                 ("delivered", {}), (None, True), ("settled", None),
                                 ("settled", 1), ("settled", False)):
                with self.subTest(phase=phase, event=event, proof=proof), self.assertRaises(ValueError):
                    self.begin()(phase, event, proof)
        with self.assertRaises(ValueError):
            self.begin()("settled", "settled", True)

    def test_every_closed_sample(self):
        for phase, event, proof in (("idle", None, None), ("idle", "settled", True),
                                    ("settled", None, None)):
            for change in (dict(admitted=13, completed=11), dict(admitted=13, active=1),
                           dict(completed=9, unknown=3), dict(pending=1), dict(refused=4),
                           dict(interval=None), dict(interval=[15, 990]), dict(revision=4),
                           dict(pid=43), dict(generation="b"*32), dict(at=30), dict(at=999)):
                with self.subTest(phase=phase, event=event, change=change), self.assertRaises(ValueError):
                    self.begin()(phase, event, proof, **change)

    def test_only_exact_source(self):
        with self.assertRaises(ValueError):
            adapt_phases((HERE / "phases.py").read_text())


if __name__ == "__main__":
    unittest.main()
