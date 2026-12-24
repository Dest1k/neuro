# SPDX-License-Identifier: MIT
"""RESIDUAL330 on the common MATCH328 logical trace and synthetic boundaries.

Only event indices are used. The output cannot attribute the gap to a cause.
"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from residual import residual


MATCH = json.loads(Path(__file__).with_name("match328-relative.json").read_bytes())["B63"]
STAGES = tuple(tuple(map(tuple, stage)) for stage in MATCH["independent_nesting"])
ZERO = tuple(tuple((tag, calls, 0, 0) for tag, calls, _, _ in stage) for stage in STAGES)
MAX = 2**63 - 1
DELTAS = ((1, -24, -16), (2, 12, 8), (3, 0, 0), (4, 12, 8), (5, 0, 0),
          (6, -3, -2), (7, -24, -16), (8, -30, -20), (9, 51, 34))


def replace(values, index, item):
    return values[:index] + (item,) + values[index + 1:]


class Residual330(unittest.TestCase):
    def test_match328_logical_coordinates(self):
        # The first mark has index 1. The stage fence starts at index 0.
        wall_step, thread_step = MATCH["logical_step"]
        pause, still = map(len, MATCH["tags"])
        self.assertEqual((pause, still, wall_step, thread_step), (38, 40, 3, 2))
        end = wall_step * pause
        edges = (0, end, end, end + wall_step * still)
        result = residual(edges, STAGES)
        self.assertIs(type(result), tuple)
        self.assertIs(type(result[-1]), tuple)
        for row in result[-1]:
            self.assertIs(type(row), tuple)
            self.assertTrue(all(type(v) is int for v in row))
        self.assertEqual(result, (3, 0, 3, 74, 78, DELTAS))
        self.assertEqual(sum(row[1] for row in DELTAS), (pause - still) * wall_step)
        self.assertEqual(sum(row[2] for row in DELTAS), (pause - still) * thread_step)

    def test_shifted_and_unequal_intervals(self):
        # Exclusive wall sums are 111 and 117. The gap belongs to neither.
        for origin in (0, 123, MAX - 258):
            edges = tuple(origin + x for x in (0, 116, 132, 258))
            self.assertEqual(residual(edges, STAGES), (5, 16, 9, 74, 78, DELTAS))
        self.assertEqual(residual((1, 112, 112, 229), STAGES), (0, 0, 0, 74, 78, DELTAS))

    def test_cannot_borrow_from_gap_or_other_stage(self):
        # All three spans have enough total room. One interval is short or
        # two individually sufficient intervals overlap.
        for edges in ((10, 120, 125, 243), (10, 122, 125, 241), (10, 123, 122, 243)):
            with self.subTest(edges=edges), self.assertRaises(ValueError):
                residual(edges, STAGES)
        with self.assertRaises(ValueError):
            residual((0, 200, 200, 400), STAGES[::-1])

    def test_thread_is_independent_of_wall(self):
        # Zero wall is legal. Only individual inputs have the 63-bit bound.
        stages = tuple(tuple((tag, calls, 0, MAX) for tag, calls, _, _ in s) for s in ZERO)
        out = residual((0, 0, MAX, MAX), stages)
        self.assertEqual(out[:5], (0, MAX, 0, 7*MAX, 6*MAX))
        self.assertEqual(out[5][1], (2, 0, MAX))
        self.assertEqual(out[5][6], (7, 0, -MAX))
        self.assertEqual(out[5][0], (1, 0, 0))

    def test_deltas_have_independent_signs(self):
        pause, still = ZERO
        pause = replace(pause, 0, (1, 1, 1, 11))
        still = replace(still, 0, (1, 1, 5, 2))
        pause = replace(pause, 5, (6, 1, 7, 3))
        still = replace(still, 3, (6, 2, 2, 8))
        out = residual((0, 8, 8, 15), (pause, still))
        self.assertEqual(out[:5], (0, 0, 0, 14, 10))
        self.assertEqual(out[5][0], (1, -4, 9))
        self.assertEqual(out[5][5], (6, 5, -5))
        self.assertEqual(sum(row[1] for row in out[-1]), 1)
        self.assertEqual(sum(row[2] for row in out[-1]), 4)

    def test_edges_inclusive_exact_int_and_order(self):
        for value in (0, MAX):
            self.assertEqual(residual((value,) * 4, ZERO),
                             (0, 0, 0, 0, 0, tuple((tag, 0, 0) for tag in range(1, 10))))
        for edges in ((-1, 0, 0, 0), (0, 0, 0, MAX+1), (2, 1, 2, 3),
                      (0, 2, 1, 3), (0, 1, 3, 2)):
            with self.subTest(edges=edges), self.assertRaises(ValueError):
                residual(edges, ZERO)
        for index in range(4):
            for bad in (False, 0.0, None, "0"):
                with self.subTest(index=index, bad=bad), self.assertRaises(ValueError):
                    residual(replace((0,) * 4, index, bad), ZERO)

    def test_tuple_shapes(self):
        class DerivedTuple(tuple):
            pass

        edges = (0, 111, 111, 228)
        for value, wrap in (
                (edges, lambda x: (x, STAGES)),
                (STAGES, lambda x: (edges, x)),
                (STAGES[1], lambda x: (edges, (STAGES[0], x))),
                (STAGES[0][0], lambda x: (edges, (replace(STAGES[0], 0, x), STAGES[1])))):
            for bad in (None, list(value), DerivedTuple(value), value[:-1], value + (value[0],)):
                with self.subTest(length=len(value), bad=type(bad)), self.assertRaises(ValueError):
                    residual(*wrap(bad))

    def test_exact_tags_calls_and_order(self):
        for stage, rows in enumerate(STAGES):
            for i, row in enumerate(rows):
                for column in (0, 1):
                    bad = replace(row, column, row[column] + 1)
                    with self.subTest(stage=stage, row=i, column=column), self.assertRaises(ValueError):
                        residual((0, 111, 111, 228), replace(STAGES, stage, replace(rows, i, bad)))
            with self.assertRaises(ValueError):
                residual((0, 111, 111, 228), replace(STAGES, stage, rows[::-1]))

    def test_row_types_and_limits(self):
        class DerivedInt(int):
            pass

        for stage, rows in enumerate(ZERO):
            for column, value in enumerate(rows[0]):
                for bad in (bool(value), DerivedInt(value), float(value), -1, MAX+1, None):
                    row = replace(rows[0], column, bad)
                    edges = (0, MAX, MAX, MAX) if stage == 0 else (0, 0, 0, MAX)
                    with self.subTest(stage=stage, column=column, bad=bad), self.assertRaises(ValueError):
                        residual(edges, replace(ZERO, stage, replace(rows, 0, row)))
        valid = (replace(ZERO[0], 0, (1, 1, MAX, 0)), ZERO[1])
        self.assertEqual(residual((0, MAX, MAX, MAX), valid)[5][0], (1, MAX, 0))


if __name__ == "__main__":
    unittest.main()
