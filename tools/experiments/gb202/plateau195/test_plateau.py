"""Deterministic CPU fixtures; no hardware data or telemetry is invented."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "live19"))

from plateau import SECOND, compare_bounds, measure_plateau


def run_data(last_rates):
    rows, warm, hold = {}, {}, {}
    for key, last_rate in zip("0123", last_rates):
        series = []
        for index in range(1410):
            stamp = index * 50_000_000
            if stamp <= 50 * SECOND:
                tiles = 1 + 10 * stamp // SECOND
            else:
                tiles = 501 + last_rate * (stamp - 50 * SECOND) // SECOND
            series.append((stamp, tiles, 1000))
        final = series[-1][1]
        series += [(71 * SECOND, final, 0), (72 * SECOND, final + 100, 1000)]
        rows[key] = series
        warm[key] = dict(first_done_ns=0)
        hold[key] = dict(ack_tiles=final)
    phases = [dict(name="cold"), dict(name="warmup", last_ns=70_500_000_000, workers=warm),
              dict(name="warm_hold", workers=hold, request_in_ns=70_510_000_000),
              dict(name="resume"), dict(name="final")]
    return dict(phases=phases, finished=True, devices=[0, 1, 2, 3]), rows


class Comparison(unittest.TestCase):
    def test_bound_relations_and_ratios(self):
        got = compare_bounds((100, 120), (80, 90))
        self.assertEqual(got["relation"], "decline")
        self.assertEqual(got["delta_tiles"], (-40, -10))
        self.assertEqual(got["rate_ratio_bounds"], (Fraction(2, 3), Fraction(9, 10)))
        self.assertTrue(got["decline_possible"])
        self.assertEqual(compare_bounds((100, 120), (90, 110))["relation"], "indeterminate")
        self.assertTrue(compare_bounds((100, 120), (90, 110))["decline_possible"])
        self.assertEqual(compare_bounds((100, 120), (130, 140))["relation"], "increase")
        self.assertEqual(compare_bounds((100, 100), (100, 100))["relation"], "flat")
        self.assertEqual(compare_bounds((0, 0), (0, 1))["rate_ratio_bounds"], (None, None))
        self.assertIsNone(compare_bounds((0, 10), (0, 10))["rate_ratio_bounds"][1])
        for first, last in (((-1, 2), (0, 1)), ((2, 1), (0, 1)),
                            ((True, 2), (0, 1)), ((0,), (0, 1))):
            with self.assertRaises(ValueError):
                compare_bounds(first, last)


class Plateau(unittest.TestCase):
    def test_one_card_and_group_decline(self):
        data, rows = run_data((5, 10, 10, 10))
        before = deepcopy(rows)
        got = measure_plateau(data, rows)
        self.assertEqual(rows, before)
        self.assertEqual((got["start_ns"], got["end_ns"]), (10 * SECOND, 70 * SECOND))
        self.assertEqual(got["first_third_ns"], (10 * SECOND, 30 * SECOND))
        self.assertEqual(got["last_third_ns"], (50 * SECOND, 70 * SECOND))
        self.assertEqual(got["by_rank"]["0"]["first_tiles"], (199, 201))
        self.assertEqual(got["by_rank"]["0"]["last_tiles"], (100, 100))
        self.assertEqual(got["declining_ranks"], ("0",))
        self.assertFalse(got["all_ranks_decline"])
        self.assertEqual(got["by_rank"]["0"]["relation"], "decline")
        for key in "123":
            self.assertEqual(got["by_rank"][key]["relation"], "indeterminate")
        self.assertEqual(got["group"]["first_tiles"], (796, 804))
        self.assertEqual(got["group"]["last_tiles"], (697, 703))
        self.assertEqual(got["group"]["relation"], "decline")

    def test_group_decline_on_every_card(self):
        data, rows = run_data((5, 5, 5, 5))
        got = measure_plateau(data, rows)
        self.assertEqual(got["declining_ranks"], ("0", "1", "2", "3"))
        self.assertTrue(got["all_ranks_decline"])
        self.assertEqual(got["group"]["relation"], "decline")

    def test_group_increase_can_hide_a_declining_card(self):
        data, rows = run_data((5, 20, 10, 10))
        got = measure_plateau(data, rows)
        self.assertEqual(got["declining_ranks"], ("0",))
        self.assertEqual(got["group"]["relation"], "increase")

    def test_only_middle_third_active(self):
        data, rows = run_data((10, 10, 10, 10))
        # Warm up until 9s, then work only from 31s through 49s.
        def tiles(t):
            return 1 + min(t, 9 * SECOND) // SECOND + min(18, max(0, t // SECOND - 31))

        for key in rows:
            rows[key] = [(t, tiles(t), duty) for t, _, duty in rows[key]]
            data["phases"][2]["workers"][key]["ack_tiles"] = tiles(70 * SECOND)
        got = measure_plateau(data, rows)["group"]
        self.assertEqual(got["first_tiles"], (0, 0))
        self.assertEqual(got["last_tiles"], (0, 0))
        self.assertEqual(got["relation"], "flat")
        self.assertEqual(got["rate_ratio_bounds"], (None, None))

    def test_duty_does_not_replace_growth_in_warmup_or_minute(self):
        data, rows = run_data((10, 10, 10, 10))
        for phase, count in (("warmup", lambda t, n: 1 if t < 10 * SECOND else n),
                             ("steady", lambda t, n: min(101, n))):
            with self.subTest(phase=phase):
                stalled = [(t, count(t, n), duty) for t, n, duty in rows["2"]]
                with self.assertRaisesRegex(ValueError, f"unproven {phase} work on rank 2"):
                    measure_plateau(data, {**rows, "2": stalled})

    def test_equal_rates_remain_indeterminate_at_boundaries(self):
        data, rows = run_data((10, 10, 10, 10))
        got = measure_plateau(data, rows)
        self.assertEqual(got["group"]["relation"], "indeterminate")
        self.assertEqual(got["declining_ranks"], ())
        self.assertTrue(got["group"]["decline_possible"])

    def test_no_shared_minute(self):
        data, rows = run_data((10, 10, 10, 10))
        data["phases"][1]["last_ns"] = 69_900_000_000
        self.assertIsNone(measure_plateau(data, rows))
        data["phases"][1]["last_ns"] = 70 * SECOND
        with self.assertRaisesRegex(ValueError, "bracket both endpoints"):
            measure_plateau(data, rows)


if __name__ == "__main__":
    unittest.main()
