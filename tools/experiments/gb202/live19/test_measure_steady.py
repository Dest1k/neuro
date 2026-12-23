"""CPU-only tests for steady-window selection and cumulative counter bounds."""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from steady_rows import steady_rows
from measure_steady import measure_steady, SECOND


def run_data():
    rows, warm, hold = {}, {}, {}
    for i, key in enumerate("0123"):
        first = i * SECOND // 100
        warm[key] = dict(first_done_ns=first)
        hold[key] = dict(ack_tiles=1600)
        rows[key] = [(first + j * 50_000_000, j + 1, 1000) for j in range(1410)]
        rows[key] += [(71 * SECOND, 1600, 0), (72 * SECOND, 2300, 1000)]
    phases = [dict(name="cold"), dict(name="warmup", last_ns=70_500_000_000, workers=warm),
              dict(name="warm_hold", workers=hold, request_in_ns=70_510_000_000),
              dict(name="resume"), dict(name="final")]
    return dict(phases=phases, finished=True, devices=[0, 1, 2, 3]), rows


class Steady(unittest.TestCase):
    def test_shared_time(self):
        data, rows = run_data()
        before = deepcopy(rows)
        got = measure_steady(data, rows)
        self.assertEqual(rows, before)
        self.assertEqual((got["start_ns"], got["end_ns"]), (10_030_000_000, 70_030_000_000))
        self.assertEqual(got["total_tiles"], (4792, 4808))
        self.assertEqual(got["total_hps"], tuple(Fraction(t * 524288, 60) for t in (4792, 4808)))

    def test_short_or_missing_boundary(self):
        data, rows = run_data()
        data["phases"][1]["last_ns"] = 70 * SECOND
        self.assertIsNone(measure_steady(data, rows))
        data["phases"][1]["last_ns"] = 70_100_000_000
        with self.assertRaises(ValueError):
            measure_steady(data, rows)

    def test_interruption(self):
        data, rows = run_data()
        for bad in (rows["1"][:20] + rows["1"][24:], rows["1"][:15] + [(790_000_000, 17, 0)]
                    + rows["1"][17:], rows["1"] + [(73 * SECOND, 0, 1000)]):
            with self.assertRaises(ValueError):
                measure_steady(data, {**rows, "1": bad})
        data["finished"] = False
        with self.assertRaises(ValueError):
            measure_steady(data, rows)

    def test_growth_required_in_both_segments_on_every_rank(self):
        data, rows = run_data()
        for key in rows:
            for phase in ("warmup", "steady"):
                with self.subTest(rank=key, phase=phase):
                    # Preserve full duty, full coverage and overall growth.
                    def stalled(t, n):
                        if phase == "warmup":
                            return 1 if t < 10_030_000_000 else n
                        return 201 if 10_030_000_000 <= t <= 70_030_000_000 else n

                    bad = [(t, stalled(t, n), duty) for t, n, duty in rows[key]]
                    with self.assertRaisesRegex(ValueError, f"unproven {phase} work on rank {key}"):
                        measure_steady(data, {**rows, key: bad})

    def test_selection(self):
        rows = [(0, 0, -1), [1, 1, 1000], (2, 2, 1000), (3, 3, 0), (4, 4, 1000)]
        self.assertEqual(steady_rows(rows, 1, 3, 3), [(1, 1), (2, 2)])
        for bad in (rows[:2], rows + [(5, 5, True)], rows + [(4, 4, 1000)],
                    rows + [(5, 5)], [(1, 1, 1000), (2, 1, 1000)]):
            with self.assertRaises(ValueError):
                steady_rows(bad, 1, 3, 3)
        for args in ((1, 3, 1), (False, 3, 3), (2, 2, 3), (1, 3, True)):
            with self.assertRaises(ValueError):
                steady_rows(rows, *args)


if __name__ == "__main__":
    unittest.main()
