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
    def barrier(self, limit=900):
        return Barrier(42, "e" * 32, BASE, 9, 12, max_lease_ns=limit)

    def test_explicit_limit(self):
        with self.assertRaises(TypeError):
            Barrier(42, "e" * 32, BASE, 9, 12)
        for limit in (None, 0, -1, True, 900.0, "900"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.barrier(limit)

    def test_operation_duration(self):
        for duration in (900, 301 * 10**9, 2**60 + 1):
            lease = (100, 100 + duration)
            idle = dict(IDLE, interval=list(lease))
            exact = self.barrier(duration)
            short = self.barrier(duration - 1)
            self.assertTrue(exact.observe(idle, 190, 210, lease))
            with self.assertRaises(ValueError):
                short.observe(idle, 190, 210, lease)
            with self.assertRaises(ValueError):
                short.observe(IDLE, 190, 210, LEASE)

    def test_interval_must_stay_bound(self):
        witness = self.barrier(10**12)
        self.assertTrue(witness.observe(IDLE, 190, 210, LEASE))
        changed = (100, 1100)
        with self.assertRaises(ValueError):
            witness.observe(dict(IDLE, at=300, interval=list(changed)), 290, 310, changed)
        with self.assertRaises(ValueError):
            self.barrier().observe(IDLE, 190, 210, (100, 1000.0))

    def test_archive_uses_original_limit(self):
        lease = (100, 100 + 300 * 10**9)
        saved = Barrier.archived(42, "e" * 32, BASE, 9, 12)
        self.assertTrue(saved.observe(dict(IDLE, interval=list(lease)), 190, 210, lease))
        over = (100, lease[1] + 1)
        saved = Barrier.archived(42, "e" * 32, BASE, 9, 12)
        with self.assertRaises(ValueError):
            saved.observe(dict(IDLE, interval=list(over)), 190, 210, over)

    def test_extend_during_drain(self):
        witness = self.barrier()
        busy = dict(IDLE, completed=0, active=1)
        self.assertFalse(witness.observe(busy, 190, 210, LEASE))
        longer = (100, 100 + 600 * 10**9)
        row = dict(busy, at=300, revision=4, interval=list(longer), refused=1)
        self.assertFalse(witness.extend(row, 290, 310, lease=longer, max_lease_ns=600 * 10**9))
        # A normal read past the original expiry must use the new revision.
        self.assertFalse(witness.observe(dict(row, at=1200), 1190, 1210, longer))
        final = (100, longer[1] + 1)
        idle = dict(IDLE, at=1300, revision=5, interval=list(final), refused=1)
        self.assertTrue(witness.extend(idle, 1290, 1310, lease=final,
                                       max_lease_ns=600 * 10**9 + 1))
        self.assertTrue(witness.observe(dict(idle, at=1400), 1390, 1410, final))

    def test_rejected_extension_keeps_cutoff(self):
        witness = self.barrier()
        busy = dict(IDLE, completed=0, active=1, refused=1)
        self.assertFalse(witness.observe(busy, 190, 210, LEASE))
        longer = (100, 1100)
        row = dict(IDLE, at=300, interval=list(longer), revision=4, refused=1)
        previous = vars(witness).copy()
        for change, lease, begin, end, limit in (
            ({"revision": 3}, longer, 290, 310, 1000),
            ({"revision": 5}, longer, 290, 310, 1000),
            ({"generation": "f" * 32}, longer, 290, 310, 1000),
            ({"unknown": 1, "completed": 0}, longer, 290, 310, 1000),
            ({"admitted": 2, "completed": 2}, longer, 290, 310, 1000),
            ({"refused": 0}, longer, 290, 310, 1000),
            ({"interval": [101, 1100]}, (101, 1100), 290, 310, 1000),
            ({"interval": [100, 900]}, (100, 900), 290, 310, 1000),
            ({"interval": list(LEASE)}, LEASE, 290, 310, 1000),
            ({}, longer, 290, 1000, 1000),
            ({}, longer, 210, 310, 1000),
            ({}, longer, 290, 310, 999),
            ({}, longer, 290, 310, 1000.0),
            ({}, longer, 290, 310, True),
        ):
            with self.subTest(change=change, lease=lease, begin=begin, end=end, limit=limit):
                with self.assertRaises(ValueError):
                    witness.extend(dict(row, **change), begin, end, lease=lease, max_lease_ns=limit)
                self.assertEqual(vars(witness), previous)
        self.assertTrue(witness.observe(dict(IDLE, at=400, refused=1), 390, 410, LEASE))

    def test_idle_extension_requires_two_quiet_observations(self):
        longer = (100, 1100)
        row = dict(IDLE, at=300, revision=4, interval=list(longer))
        for before, after, idle in (
            (dict(IDLE, pending=1), row, True),
            (dict(IDLE, active=1, completed=0), row, True),
            (IDLE, dict(row, pending=1), True),
            (IDLE, dict(row, active=1, admitted=2), True),
            (IDLE, row, 1),
        ):
            witness = self.barrier()
            witness.observe(before, 190, 210, LEASE)
            with self.assertRaises(ValueError):
                witness.extend(after, 290, 310, lease=longer, max_lease_ns=1000, idle=idle)
            self.assertEqual(witness.lease, LEASE)
        witness = self.barrier()
        self.assertTrue(witness.observe(IDLE, 190, 210, LEASE))
        self.assertTrue(witness.extend(row, 290, 310, lease=longer, max_lease_ns=1000, idle=True))
        self.assertTrue(witness.observe(dict(row, at=400), 390, 410, longer))

    def test_only_live_unfinished_drains_may_extend_by_default(self):
        unopened, idle, failed = self.barrier(), self.barrier(), self.barrier()
        idle.observe(IDLE, 190, 210, LEASE)
        busy = dict(IDLE, active=1, completed=0)
        archived = Barrier.archived(42, "e" * 32, BASE, 9, 12)
        for witness in (failed, archived):
            witness.observe(busy, 190, 210, LEASE)
        with self.assertRaises(ValueError):
            failed.observe(busy, 190, 210, LEASE)
        for witness in (unopened, idle, failed, archived):
            with self.assertRaises(ValueError):
                row = dict(IDLE, at=300, interval=[100, 1100], revision=4)
                witness.extend(row, 290, 310, lease=(100, 1100), max_lease_ns=1000)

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
                Barrier(42, "e" * 32, before, 9, 12, max_lease_ns=900, reconciled=stale)
        witness = Barrier(42, "e" * 32, before, 9, 12, max_lease_ns=900, reconciled=ack)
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
            Barrier(42, "e" * 32, dict(BASE, unknown=1, active=0), 9, 12, max_lease_ns=900)


if __name__ == "__main__":
    unittest.main()
