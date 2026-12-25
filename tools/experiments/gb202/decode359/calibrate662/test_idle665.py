"""Synthetic status records only."""

import unittest

from .idle665 import Idle


LEASE = (20, 100)


def opened(**changes):
    row = dict(pid=7, generation="a" * 32, at=10, revision=2, interval=None,
               admitted=9, completed=5, unknown=1, active=3, pending=2, refused=4)
    return dict(row, **changes)


def closed(at=30, **changes):
    return dict(opened(at=at, revision=3, interval=list(LEASE), active=0, pending=0,
                       completed=8), **changes)


def restored(**changes):
    return dict(closed(at=60, revision=4, interval=None), **changes)


def start():
    return Idle(opened(), unknown_floor=1)


class IdleTests(unittest.TestCase):
    def rejected(self, idle, operation, *args):
        with self.assertRaises(ValueError):
            operation(*args)
        # A later good snapshot cannot authorize further work.
        for fn, valid in ((idle.drain, (closed(35), LEASE)), (idle.check, (closed(40),)),
                          (idle.reopened, (restored(),))):
            with self.assertRaises(ValueError):
                fn(*valid)

    def test_partial_drain(self):
        idle = start()
        self.assertIs(idle.drain(closed(20, active=2, completed=6), LEASE), False)
        self.assertIs(idle.drain(closed(21, pending=0, active=1, completed=7), LEASE), False)
        self.assertIs(idle.drain(closed(25, refused=6), list(LEASE)), True)
        self.assertIs(idle.check(closed(30, refused=6)), True)
        self.assertIs(idle.reopened(restored(refused=6)), True)

    def test_unchanged_recovery(self):
        for revision in (2, 4):
            before = opened(revision=revision)
            idle = Idle(before, unknown_floor=1)
            self.assertTrue(idle.unchanged(dict(before, at=20)))
            self.assertTrue(idle.serving(dict(before, at=30, admitted=11, completed=7)))
            with self.assertRaises(ValueError):
                idle.unchanged(dict(before, at=40))
        for bad in (opened(), opened(at=20, pid=8), opened(at=20, generation="b"*32),
                    opened(at=20, unknown=2, admitted=10), opened(at=20, revision=4),
                    opened(at=20, interval=list(LEASE)), opened(at=20, refused=3)):
            idle = start()
            self.rejected(idle, idle.unchanged, bad)
        idle = start()
        self.assertFalse(idle.drain(closed(pending=1), LEASE))
        self.rejected(idle, idle.unchanged, opened(at=40))

    def test_health_cannot_change_revision(self):
        idle = start()
        self.assertTrue(idle.unchanged(opened(at=20)))
        self.rejected(idle, idle.serving, restored())
        idle = start()
        self.assertTrue(idle.reopened(restored(), recovering=True))
        self.rejected(idle, idle.serving, restored(at=70, revision=2))
        with self.assertRaises(ValueError):
            start().reopened(opened(at=20), recovering=True)

    def test_pending_is_separate(self):
        idle = start()
        self.assertIs(idle.drain(closed(pending=1), LEASE), False)
        self.assertIs(idle.drain(closed(40), LEASE), True)
        self.assertIs(idle.reopened(restored(admitted=12, completed=9, active=2,
                                             pending=1, refused=5)), True)
        self.rejected(idle, idle.reopened, restored(at=70))

    def test_no_clients_and_no_aliasing(self):
        base = opened(active=0, pending=0, admitted=0, completed=0, unknown=0)
        idle = Idle(base, unknown_floor=0)
        lease = list(LEASE)
        row = dict(base, at=20, revision=3, interval=lease)
        base["pid"] = 55
        self.assertIs(idle.drain(row, lease), True)
        row["pid"] = 56
        lease[1] = 77
        good = closed(40, admitted=0, completed=0, unknown=0)
        self.assertIs(idle.check(good), True)
        self.assertIs(idle.check(dict(good, at=50)), True)
        self.assertIs(idle.reopened(dict(good, at=60, interval=None, revision=4)), True)

    def test_initial_status(self):
        for floor in (True, 1.0, -1, 0, 2, None):
            with self.assertRaises(ValueError):
                Idle(opened(), unknown_floor=floor)
        for bad in (None, {}, opened(at=0), opened(revision=-1), opened(revision=True),
                    opened(interval=[5, 15]),
                    opened(pid=1), opened(pid=2**31), opened(pending=-1), opened(active=0),
                    opened(generation="A" * 32), opened(generation="a" * 31),
                    opened(cancelled=1, cancelled_slot="b" * 64, admitted=10)):
            with self.assertRaises(ValueError):
                Idle(bad, unknown_floor=1)

    def test_new_baseline_requires_a_new_instance(self):
        first = start()
        self.assertTrue(first.drain(closed(), LEASE))
        open_again = restored(admitted=10, active=1)
        self.assertTrue(first.reopened(open_again))
        second = Idle(open_again, unknown_floor=1)
        lease = [80, 175]
        row = dict(open_again, interval=lease, revision=5, at=81)
        self.rejected(first, first.drain, row, lease)
        self.assertFalse(second.drain(row, lease))
        row.update(at=85, active=0, completed=9)
        self.assertTrue(second.drain(row, lease))
        self.assertTrue(second.check(dict(row, at=90)))
        self.assertTrue(second.reopened(dict(row, interval=None, revision=6, at=110)))
        for stale in (3, 4, 6):
            idle = Idle(open_again, unknown_floor=1)
            self.rejected(idle, idle.drain, dict(row, revision=stale), lease)
        idle = Idle(open_again, unknown_floor=1)
        self.assertTrue(idle.drain(row, lease))
        self.rejected(idle, idle.reopened, dict(open_again, at=90))
        idle = Idle(open_again, unknown_floor=1)
        self.assertTrue(idle.drain(row, lease))
        self.rejected(idle, idle.check, dict(row, at=90, revision=3))

    def test_bad_first_edge(self):
        for bad in (closed(admitted=10, completed=9), closed(admitted=8, completed=7),
                    closed(active=4, completed=4), closed(pending=3), closed(refused=3),
                    closed(admitted=9, completed=7, unknown=2), closed(unknown=0, completed=9),
                    closed(pid=8), closed(generation="b" * 32), closed(revision=4),
                    closed(interval=LEASE), closed(interval=None), closed(interval=[20, 99]),
                    closed(100), closed(19), closed(slot=None), closed(active=False),
                    closed(cancelled=1, cancelled_slot="c" * 64, completed=7)):
            idle = start()
            self.rejected(idle, idle.drain, bad, LEASE)
        for bad in (None, (20,), (10, 100), [20, 20], [20.0, 100], [False, 100]):
            idle = start()
            self.rejected(idle, idle.drain, closed(interval=bad), bad)

    def test_changed_drain(self):
        for bad in (closed(30), closed(29), closed(40, interval=[20, 110]),
                    closed(40, active=2, completed=6), closed(40, pending=2),
                    closed(40, admitted=10, completed=9)):
            idle = start()
            self.assertFalse(idle.drain(closed(active=1, completed=7, pending=1), LEASE))
            self.rejected(idle, idle.drain, bad, bad["interval"])

    def test_invalid_order(self):
        idle = start()
        self.rejected(idle, idle.check, closed())
        idle = start()
        self.assertFalse(idle.drain(closed(pending=1), LEASE))
        self.rejected(idle, idle.reopened, restored())
        idle = start()
        self.assertTrue(idle.drain(closed(), LEASE))
        self.rejected(idle, idle.drain, closed(32), LEASE)

    def test_refused_only_is_not_gpu_demand(self):
        idle = start()
        self.assertTrue(idle.drain(closed(), LEASE))
        self.assertTrue(idle.check(closed(31, refused=5)))
        self.assertTrue(idle.check(closed(32, refused=8)))
        self.rejected(idle, idle.check, closed(33, refused=7))
        for change in (dict(admitted=10, active=1), dict(pending=1),
                       dict(unknown=2, completed=7),
                       dict(cancelled=1, cancelled_slot="c"*64, completed=7)):
            idle = start()
            self.assertTrue(idle.drain(closed(), LEASE))
            self.rejected(idle, idle.check, closed(31, refused=5, **change))

    def test_idle_and_reopen(self):
        for bad in (closed(), closed(31, pending=1),
                    closed(31, admitted=10, completed=9), closed(31, completed=7, unknown=2),
                    closed(31, generation="c" * 32), closed(31, interval=[20, 101]),
                    closed(31, interval=None), closed(100)):
            idle = start()
            self.assertTrue(idle.drain(closed(), LEASE))
            self.rejected(idle, idle.check, bad)
        for bad in (restored(at=30), restored(revision=3), restored(interval=list(LEASE)),
                    restored(unknown=2, completed=7), restored(unknown=0, completed=9),
                    restored(pid=8), restored(generation="b" * 32), restored(refused=3),
                    restored(admitted=8, completed=7), restored(active=1, completed=7)):
            idle = start()
            self.assertTrue(idle.drain(closed(), LEASE))
            self.rejected(idle, idle.reopened, bad)


if __name__ == "__main__":
    unittest.main()
