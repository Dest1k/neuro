"""ACCOUNT18. Public counter history and sender evidence are independent."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from operator_cutover import open_progress, service_accounting
from service_history import review_history
from test_service16 import encode, record


GATEWAY = (7, "a" * 32)


class Accounting(unittest.TestCase):
    def setUp(self):
        # Aggregate counters only. All times, identities and ownership bits are synthetic.
        self.prior = dict(revision=18, at=1, open=True, read_ns=1, admitted=2671,
                          completed=2647, active=3, pending=0, unknown=21, refused=16)
        self.data = record()
        self.data.update(begin=2, end=9)
        self.rows = [self.data[name][key] for name in ("first", "second")
                     for key in ("left", "right")] + [self.data["final"]]
        for at, row in enumerate(self.rows, 3):
            row.update(dict(self.prior, at=at, admitted=2858, completed=2835,
                            active=1, unknown=22))

    def account(self, gateway=GATEWAY):
        return service_accounting(self.prior, self.data, prior_gateway=GATEWAY, gateway=gateway)

    def test_loss_before_first_is_not_a_loss_during_the_readings(self):
        before = deepcopy(self.data)
        report = self.account()
        self.assertEqual(self.data, before)
        self.assertEqual(report["to_first"], dict(admitted=187, completed=188, active=-2,
                                                  pending=0, unknown=1, refused=0))
        self.assertFalse(any(report["within"].values()))
        self.assertEqual(report["last_seen"], dict(self.rows[-1], pid=7,
                                                   generation="a" * 32, interval=None))
        self.assertEqual(review_history(*encode(self.data), runtime=1), (2, 2))
        for flags in ([True, False], [False, False]):
            self.data["direct_flags"][0][0] = [flags]
            with self.assertRaises(ValueError):
                review_history(*encode(self.data), runtime=1)
            self.assertEqual(self.account(), report)

    def test_independent_rejection_of_bad_public_history(self):
        self.rows[1].update(unknown=21, active=2)
        with self.assertRaises(ValueError):
            self.account()
        self.assertEqual(review_history(*encode(self.data), runtime=1), (2, 2))

    def test_open_activity_and_uncertainty_can_change_again(self):
        for row in self.rows[2:]:
            row.update(unknown=23, active=2, pending=1, admitted=2860)
        report = self.account()
        self.assertEqual(report["within"]["unknown"], 1)
        self.assertEqual(report["last_seen"]["pending"], 1)
        latest = self.rows[-1]
        with self.assertRaises(ValueError):
            open_progress(latest, dict(latest, at=10, active=3, unknown=22))
        self.assertTrue(open_progress(latest, dict(latest, at=10, completed=2837,
                                                  active=0, pending=0)))

    def test_incomplete_or_discontinuous(self):
        for gateway in ((8, GATEWAY[1]), (7, "b" * 32), None):
            with self.subTest(gateway=gateway), self.assertRaises(ValueError):
                self.account(gateway)
        target = self.rows[3]
        original = dict(target)
        for changes in (dict(at=5), dict(read_ns=True), dict(read_ns=10**9),
                        dict(revision=19), dict(open=False), dict(pending=-1),
                        dict(refused=15), dict(active=0), dict(active=True),
                        dict(admitted=2857, active=0), dict(completed=2834, active=2),
                        dict(interval=[1, 2])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                target.update(changes)
                self.account()
            target.clear()
            target.update(original)
        del self.data["final"]
        with self.assertRaises(ValueError):
            self.account()


if __name__ == "__main__":
    unittest.main()
