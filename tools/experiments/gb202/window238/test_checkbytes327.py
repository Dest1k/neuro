# SPDX-License-Identifier: MIT
"""Two epochs of logical byte counts. AUDIT321 slices are model inputs only."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checkbytes import checkbytes


LIMIT = 16 * 1024**2


def snapshots(size=1):
    return [[epoch, rank, size, size, 0, 0, 0] for epoch in (1, 2) for rank in range(4)]


class CheckBytes327(unittest.TestCase):
    def assert_totals(self, rows, expected):
        before = [row.copy() for row in rows]
        result = checkbytes(rows)
        self.assertEqual(rows, before)
        self.assertIs(type(result), tuple)
        for sums in result:
            self.assertIs(type(sums), tuple)
            self.assertTrue(all(type(n) is int for n in sums))
        self.assertEqual(result, expected)

    def test_audit321_model(self):
        models = json.loads(Path(__file__).with_name("audit321-relative.json").read_bytes())["model"]
        expected = {
            "B59": ((236_499, 236_684, 472_998, 185, 3, 5, 8),
                    (237_791, 237_976, 475_582, 185, 4, 5, 9)),
            "B63": ((236_532, 236_754, 473_064, 222, 4, 6, 8),
                    (237_824, 238_009, 475_648, 185, 4, 5, 8)),
        }
        for run, totals in expected.items():
            with self.subTest(run=run):
                rows = []
                for epoch, sums in zip(models[run], totals, strict=True):
                    self.assertIs(epoch["fast"], True)
                    self.assertEqual(set(epoch["rank_slices"]), {"0", "1", "2", "3"})
                    for rank in range(4):
                        cut = epoch["rank_slices"][str(rank)]
                        covered = cut["pending_covered"] + cut["added_covered"]
                        rows.append([epoch["epoch"], rank, cut["capture_bytes"], cut["still_bytes"],
                                     cut["pending_rows"], cut["added_rows"], covered])
                    full, fast = epoch["counts"]["pause"], epoch["counts"]["still"]
                    self.assertEqual(sums, (full["read_bytes"], fast["read_bytes"], fast["prefix_bytes"],
                                            fast["progress_bytes"], epoch["pending_rows"],
                                            fast["progress_rows"], epoch["extension_rows_before_end"]))
                self.assert_totals(rows, totals)

    def test_inclusive_snapshot_limits_and_empty_tail(self):
        for size in (1, LIMIT):
            rows = snapshots(size)
            for row in rows:
                row[4] = row[6] = size
            total = 4 * size
            self.assert_totals(rows, ((total, total, 2 * total, 0, total, 0, total),) * 2)

    def test_inclusive_row_widths_and_coverage(self):
        # Both endpoints, multiple rows, and a mixture of widths in one tail.
        rows = snapshots()
        rows[4][2:] = [1, 14, 1, 1, 2]
        rows[5][2:] = [1, 99, 0, 2, 0]
        rows[6][2:] = [1, 27, 1, 2, 2]
        rows[7][2:] = [1, 63, 0, 2, 1]
        self.assert_totals(rows, ((4, 4, 8, 0, 0, 0, 0), (4, 203, 8, 199, 2, 7, 5)))

    def test_strict_list_shapes(self):
        class DerivedList(list):
            pass

        rows = snapshots()
        for bad in (None, tuple(rows), DerivedList(rows), iter(rows), rows[:-1], rows + rows[:1]):
            with self.subTest(outer=type(bad)), self.assertRaises(ValueError):
                checkbytes(bad)
        last = rows[-1]
        for bad in (None, tuple(last), DerivedList(last), last[:-1], last + [0]):
            with self.subTest(inner=type(bad)), self.assertRaises(ValueError):
                checkbytes(rows[:-1] + [bad])

    def test_every_column_requires_exact_int(self):
        class DerivedInt(int):
            pass

        # The first row contains only zero and one, so bool preserves numeric equality.
        for column, value in enumerate(snapshots()[0]):
            for bad in (bool(value), float(value), DerivedInt(value), str(value), None):
                rows = snapshots()
                rows[0][column] = bad
                with self.subTest(column=column, kind=type(bad)), self.assertRaises(ValueError):
                    checkbytes(rows)

    def test_position_binds_epoch_and_rank(self):
        for i in range(8):
            for column, value in ((0, 2 if i < 4 else 1), (1, (i + 1) % 4)):
                rows = snapshots()
                rows[i][column] = value
                with self.subTest(index=i, column=column), self.assertRaises(ValueError):
                    checkbytes(rows)
        rows = snapshots()
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            checkbytes(rows)

    def test_snapshot_bounds_and_order(self):
        for p, s, new in ((0, 0, 0), (-1, 12, 1), (2, 1, 0),
                          (LIMIT, LIMIT + 13, 1), (LIMIT + 1, LIMIT + 1, 0)):
            rows = snapshots(LIMIT)
            rows[4 if s > LIMIT else 0][2:] = [p, s, 0, new, 0]
            with self.subTest(p=p, s=s), self.assertRaises(ValueError):
                checkbytes(rows)

    def test_each_next_capture_covers_previous_refresh(self):
        rows = snapshots()
        for rank, size in enumerate((125, 35, 75, 55)):
            rows[rank][2:] = [size - 13, size, 0, 1, 0]
            rows[rank + 4][2:4] = [size, size]
        self.assert_totals(rows, ((238, 290, 476, 52, 0, 4, 0), (290, 290, 580, 0, 0, 0, 0)))
        for rank in range(4):
            bad = [row.copy() for row in rows]
            # Offset the missing byte on another rank to keep both epoch totals unchanged.
            for i, delta in ((rank, -1), ((rank + 1) % 4, 1)):
                bad[i + 4][2] += delta
                bad[i + 4][3] += delta
            with self.subTest(rank=rank), self.assertRaises(ValueError):
                checkbytes(bad)

    def test_tail_bounds_per_rank(self):
        for new, delta in ((0, 1), (1, 0), (1, 12), (1, 50), (2, 25), (2, 99)):
            rows = snapshots()
            rows[6][2:] = [1, 1 + delta, 0, new, 0]
            # Fleet-wide averages remain inside the allowed interval.
            rows[7][2:] = [1, 75, 0, 2, 0]
            with self.subTest(new=new, delta=delta), self.assertRaises(ValueError):
                checkbytes(rows)

    def test_invalid_counters(self):
        for pending, new, covered in ((-1, 1, 0), (1, -1, 0), (0, 1, -1),
                                      (2, 1, 1), (1, 1, 3), (0, 0, 1)):
            rows = snapshots()
            rows[7][2:] = [1, 1 + 13 * max(0, new), pending, new, covered]
            with self.subTest(pending=pending, new=new, covered=covered), self.assertRaises(ValueError):
                checkbytes(rows)


if __name__ == "__main__":
    unittest.main()
