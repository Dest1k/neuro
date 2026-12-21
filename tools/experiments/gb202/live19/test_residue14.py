"""Recorded and synthetic observations. No host or service access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from residue_observation import check_service, classify_direct


class ResidueObservation(unittest.TestCase):
    def setUp(self):
        coord = dict(ready=True, no_hold=True, gpu_known=True, generation=1,
                     unknown=0, active=1)
        self.row = dict(coord=coord, coord_end=coord.copy(), runtime=1,
                        engine=dict(complete=True, active=1, unknown=0, busy=True),
                        paired=False, front=False, reads=[], owners=[])

    def test_exit13_without_history_is_inconclusive(self):
        with self.assertRaises(ValueError):
            check_service(self.row)

    def test_busy_is_separate_from_pairing(self):
        self.row.update(reads=[("paired", 10), ("paired", 20)],
                        owners=[True, True], paired=True)
        self.assertEqual(check_service(self.row), "paired")

    def test_residue14_paired_tail_cannot_clear_sender(self):
        # Relative nanoseconds from the independent check after retirement.
        reads = [("sender", 38_224_788), ("paired", 83_767_684),
                 ("paired", 129_202_240)]
        owners = [False, True, True]
        self.row.update(reads=reads, owners=owners, paired=True)
        with self.assertRaisesRegex(ValueError, "unverified owner"):
            check_service(self.row)
        # Dropping the first observation would silently change the decision.
        tail = dict(self.row, reads=reads[1:], owners=owners[1:])
        self.assertEqual(check_service(tail), "paired")

    def test_known_transition_not_a_completed_check(self):
        for state in ("transition", "unmatched", "receive-queue"):
            self.row.update(reads=[(state, 10), ("paired", 250_000_000)],
                            owners=[True, True])
            self.assertEqual(check_service(self.row), "incomplete")

    def test_time_and_count_limits(self):
        self.assertEqual(classify_direct([("paired", 1), ("paired", 250_000_000)],
                                         [True, True], False), "incomplete")
        self.assertEqual(classify_direct([("transition", i) for i in range(8)],
                                         [True] * 8, False), "incomplete")
        with self.assertRaises(ValueError):
            classify_direct([("paired", 1), ("paired", 250_000_000)], [True, True], True)

    def test_unknown_owner_cannot_be_overwritten(self):
        for name in ("sender", "unowned", "duplicate", "listeners", "listener-address",
                     "unclassified"):
            with self.assertRaises(ValueError):
                classify_direct([(name, 1), ("paired", 2), ("paired", 3)],
                                [True] * 3, True)
        with self.assertRaises(ValueError):
            classify_direct([("transition", 1), ("paired", 2), ("paired", 3)],
                            [False, True, True], True)

    def test_missing_or_changed_access_fails(self):
        for owners in ([], [False], [None], [1]):
            with self.assertRaises(ValueError):
                classify_direct([("transition", 1)], owners, False)

    def test_service_uncertainty_remains_a_stop(self):
        self.row.update(reads=[("transition", 1)], owners=[True])
        for name, updates in (("engine", dict(complete=False)), ("engine", dict(unknown=1)),
                              ("coord", dict(generation=2)), ("coord_end", dict(unknown=1)),
                              ("coord", dict(no_hold=False)), ("coord_end", dict(gpu_known=False))):
            row = dict(self.row, **{name: dict(self.row[name], **updates)})
            with self.assertRaises(ValueError):
                check_service(row)


if __name__ == "__main__":
    unittest.main()
