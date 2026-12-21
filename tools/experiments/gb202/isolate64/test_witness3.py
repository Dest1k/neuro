"""Run locally with python3 -IBS test_witness3.py."""

import runpy
import unittest
from pathlib import Path

Barrier = runpy.run_path(str(Path(__file__).with_name("gateway_witness3.py")))[
    "Barrier"
]
LEASE = (100, 1000)
BASE = {
    "pid": 42,
    "generation": "e" * 32,
    "at": 10,
    "interval": None,
    "revision": 2,
    "admitted": 1,
    "active": 1,
    "completed": 0,
    "unknown": 0,
    "refused": 0,
    "pending": 0,
}
IDLE = dict(BASE, at=200, interval=list(LEASE), revision=3, completed=1, active=0)


class Witness(unittest.TestCase):
    def barrier(self):
        return Barrier(42, "e" * 32, BASE, 9, 12)

    def test_existing(self):
        witness = self.barrier()
        self.assertFalse(
            witness.observe(dict(IDLE, admitted=2, active=1), 199, 205, LEASE)
        )
        cleared = dict(IDLE, at=250, admitted=2, completed=2, refused=1)
        self.assertFalse(witness.observe(dict(cleared, pending=1), 248, 253, LEASE))
        self.assertTrue(witness.observe(dict(cleared, at=300), 299, 303, LEASE))

    def test_corruption(self):
        for change in (
            {"pid": 43},
            {"at": 0},
            {"unknown": 1, "completed": 0},
            {"active": False},
            {"generation": "f" * 32},
            {"unknown": -1},
            {"revision": 5},
            {"interval": None},
            {"interval": [101, 1000]},
            {"admitted": 2},
            {"completed": 1.0},
            {"extra": 0},
        ):
            with self.subTest(change=change):
                witness = self.barrier()
                with self.assertRaises(ValueError):
                    witness.observe(dict(IDLE, **change), 190, 210, LEASE)
                with self.assertRaises(ValueError):
                    witness.observe(IDLE, 190, 210, LEASE)

    def test_interleaving(self):
        for change in (
            {"admitted": 2, "completed": 2},
            {"active": 1, "completed": 0},
            {"refused": 0},
            {"revision": 4},
        ):
            with self.subTest(change=change):
                witness = self.barrier()
                self.assertTrue(witness.observe(dict(IDLE, refused=1), 190, 210, LEASE))
                row = dict(IDLE, at=300, refused=2)
                with self.assertRaises(ValueError):
                    witness.observe(dict(row, **change), 295, 310, LEASE)

    def test_reconciled_history(self):
        before = dict(BASE, unknown=1, active=0)
        ack = (42, "e" * 32, 10, 1)
        for stale in (
            ack[:-1],
            (*ack[:2], 9, 1),
            (42, "b" * 32, 10, 1),
            (*ack[:3], True),
        ):
            with self.assertRaises(ValueError):
                Barrier(42, "e" * 32, before, 9, 12, reconciled=stale)
        witness = Barrier(42, "e" * 32, before, 9, 12, reconciled=ack)
        row = dict(IDLE, unknown=1, completed=0)
        self.assertTrue(witness.observe(row, 190, 210, LEASE))
        with self.assertRaises(ValueError):
            witness.observe(dict(row, at=300, unknown=2, admitted=2), 290, 310, LEASE)

    def test_expiry(self):
        with self.assertRaises(ValueError):
            self.barrier().observe(IDLE, 198, 1000, LEASE)
        with self.assertRaises(ValueError):
            self.barrier().observe(IDLE, 99, 210, LEASE)
        with self.assertRaises(ValueError):
            Barrier(42, "e" * 32, dict(BASE, unknown=1, active=0), 9, 12)


if __name__ == "__main__":
    unittest.main()
