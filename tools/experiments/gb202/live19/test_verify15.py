"""Tests with synthetic tables. No connections or hardware access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_service import require_observation, sender_flags


def table(*rows):
    return "sl local_address rem_address st\n" + "\n".join(
        "1: source %s %s 0 0 0 0 0 %d" % row for row in rows
    )


def flags(rows, readers, proxies):
    return sender_flags(table(*rows), "a", "b", readers, proxies, lambda x: (x, 30000))


class ServiceCheck(unittest.TestCase):
    def setUp(self):
        coord = dict(ready=True, no_hold=True, gpu_known=True, generation=1,
                     unknown=0, active=1)
        self.row = dict(coord=coord, coord_end=coord.copy(), runtime=1,
                        engine=dict(complete=True, active=1, unknown=0, busy=True),
                        paired=True, front=False, reads=[("paired", 10), ("paired", 20)],
                        owners=[True, True])

    def test_three_distinct_failures(self):
        for left, right in ((True, False), (False, True), (False, False)):
            sets = ({1} if left else set(), {1} if right else set())
            sample = flags([("a", "01", 1)], sets, ({1}, {1}))
            self.assertEqual(sample, [[left, right]])
            with self.assertRaises(ValueError):
                require_observation(self.row, [sample, []])

    def test_roles_and_mixed_senders(self):
        sample = flags([("a", "01", 1), ("b", "02", 2), ("b", "06", 3),
                        ("b", "01", 4), ("c", "01", 5)],
                       ({1, 2}, {1, 2}), ({4}, {2, 4}))
        self.assertEqual(sample, [[True, True], [False, True], [True, True]])
        with self.assertRaises(ValueError):
            require_observation(self.row, [[], sample])

    def test_current_demand_allowed(self):
        self.assertEqual(require_observation(self.row, [[[True, True]], []]), "paired")

    def test_ownership_check_cannot_be_replaced(self):
        row = dict(self.row, reads=[("sender", 5)] + self.row["reads"],
                   owners=[False, True, True])
        with self.assertRaisesRegex(ValueError, "unverified owner"):
            require_observation(row, [[], [], []])

    def test_incomplete_is_not_success(self):
        row = dict(self.row, paired=False, reads=[("transition", 5)], owners=[True])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            require_observation(row, [[]])

    def test_verify15_preserves_both_misses_even_after_two_matches(self):
        # Counts, flags and elapsed times only. Order within a sample is immaterial.
        ok = [[True, True]] * 8
        mixed = ok + [[True, False], [False, False]]
        reads = [("paired", 49_336_751), ("sender", 87_983_336),
                 ("paired", 135_790_988), ("paired", 181_725_293)]
        row = dict(self.row, reads=reads, owners=[True, False, True, True])
        with self.assertRaisesRegex(ValueError, "unverified owner"):
            require_observation(row, [ok, mixed, ok, ok])
        # A summary that lost the failure still conflicts with the original bits.
        folded = dict(row, reads=[("paired", 10), ("paired", 20)], owners=[True, True])
        with self.assertRaisesRegex(ValueError, "unverified sender"):
            require_observation(folded, [mixed, ok])
        # The tail alone would lose the refusal.
        tail = dict(row, reads=reads[-2:], owners=row["owners"][-2:])
        self.assertEqual(require_observation(tail, [ok, ok]), "paired")

    def test_missing_and_invalid_bits(self):
        for samples in (None, [], [[]], [[], None], [[], [[True]]], [[[1, 1]], []]):
            with self.assertRaises(ValueError):
                require_observation(self.row, samples)

    def test_bad_input_and_no_owner(self):
        with self.assertRaises(ValueError):
            sender_flags("bad", "a", "b", (), (), None)
        self.assertEqual(flags([("a", "01", 0)], ({0}, {0}), (set(), set())),
                         [[False, False]])


if __name__ == "__main__":
    unittest.main()
