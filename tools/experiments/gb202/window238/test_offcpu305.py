# SPDX-License-Identifier: MIT
"""CLOCK305. Compare each bound with actual integer placements of all samples."""
from itertools import combinations_with_replacement, product
import unittest

if __package__:
    from .offcpu import offcpu
else:
    from offcpu import offcpu


MAX = (1 << 63) - 1


def enumerate_bounds(rows):
    """Enumerate compatible timelines without reducing or propagating brackets."""
    cpu_steps = [b[1] - a[1] for a, b in zip(rows, rows[1:])]
    choices = [range(before, after + 1) for before, _, after in rows]
    feasible = []
    for t in product(*choices):
        gaps = tuple(t[i+1] - t[i] - step for i, step in enumerate(cpu_steps))
        if min(gaps) >= 0:
            feasible.append(gaps)
    if not feasible:
        return None
    return tuple((min(column), max(column)) for column in zip(*feasible))


class OffCPU305(unittest.TestCase):
    def test_all_small_ordered_brackets(self):
        for size in (2, 3, 4):
            for endpoints in combinations_with_replacement(range(5), 2 * size):
                for cpu in combinations_with_replacement(range(5), size):
                    rows = tuple(zip(endpoints[::2], cpu, endpoints[1::2]))
                    expected = enumerate_bounds(rows)
                    if expected is None:
                        with self.assertRaises(ValueError, msg=rows):
                            offcpu(rows)
                    else:
                        self.assertEqual(offcpu(rows), expected, rows)

    def test_incompatible_middle_despite_feasible_pairs(self):
        # The first pair forces t[1] = 2 and the last forces t[1] = 1.
        rows = ((0, 0, 0), (1, 2, 2), (3, 4, 3))
        self.assertEqual(offcpu(rows[:2]), ((0, 0),))
        self.assertEqual(offcpu(rows[1:]), ((0, 0),))
        with self.assertRaises(ValueError):
            offcpu(rows)

    def test_constraints_from_both_sides(self):
        rows = ((0, 0, 0), (1, 2, 3), (4, 2, 6), (7, 4, 7))
        self.assertEqual(offcpu(rows[1:3]), ((1, 5),))
        self.assertEqual(offcpu(rows[:-1])[1], (1, 4))
        self.assertEqual(offcpu(rows[1:])[0], (1, 4))
        self.assertEqual(offcpu(rows), ((0, 1), (1, 3), (0, 1)))

    def test_separate_extrema(self):
        # The maxima sum to four even though the total duration is three.
        rows = ((0, 0, 0), (1, 0, 2), (3, 0, 3))
        self.assertEqual(offcpu(rows), ((1, 2), (1, 2)))

    def test_limits_and_touching_brackets(self):
        rows = ((0, MAX, 0),) * 31 + ((0, MAX, MAX),)
        actual = offcpu(rows)
        self.assertIs(type(actual), tuple)
        self.assertEqual(actual, ((0, 0),) * 30 + ((0, MAX),))
        for pair in actual:
            self.assertIs(type(pair), tuple)
            self.assertTrue(all(type(value) is int for value in pair))
        self.assertEqual(offcpu(((0, 0, 0), (MAX, MAX, MAX))), ((0, 0),))
        self.assertEqual(offcpu(((0, 0, 2), (2, 0, 4))), ((0, 4),))

    def test_invalid_shapes_and_order(self):
        class TupleSubclass(tuple):
            pass

        row = (1, 1, 1)
        for rows in (None, [], (), (row,), (row,) * 33, [row, row], TupleSubclass((row, row)),
                     (row, None), (row, list(row)), (TupleSubclass(row), row),
                     (row, (1, 1)), (row, (1, 1, 1, 1)),
                     (row, (3, 1, 2)), ((0, 0, 2), (1, 0, 3)),
                     ((2, 0, 2), (0, 0, 1)), (row, (3, 0, 3)),
                     ((0, 0, 0), (0, 1, 0))):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                offcpu(rows)

    def test_strict_integer_fields(self):
        class IntSubclass(int):
            pass

        for field in range(3):
            for bad in (False, True, 1.0, "1", IntSubclass(1), None, -1, MAX + 1):
                row = [0, 0, 2]
                row[field] = bad
                with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                    offcpu((tuple(row), (3, 1, 4)))


if __name__ == "__main__":
    unittest.main()
