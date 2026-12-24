# SPDX-License-Identifier: MIT
import unittest
from fractions import Fraction

from windows436 import combine


H = 7
WINDOWS = ((1_000, 3_000), (5_000, 9_000))
ELAPSED = (0, 20_000)
DURATIONS = [end - start for start, end in WINDOWS]
TOTAL_DECODE = sum(DURATIONS)


def make_stub(bounds, classified, *, mutate=None):
    calls = []

    def summarize(cards, *, decode_ns, elapsed_ns, clock_id,
                  tiles_per_attempt):
        start, end = decode_ns
        duration = end - start
        elapsed_duration = elapsed_ns[1] - elapsed_ns[0]
        rows = {}
        interval_bounds = bounds[(start, end)]
        known_bound = 0
        missing = False
        for rank in cards:
            total = classified[rank]
            bound = interval_bounds[rank]
            if bound is None:
                lower_speed = None
                missing = True
            else:
                known_bound += bound
                lower_speed = Fraction(bound * H, duration * 1000)
            rows[rank] = {
                "closed_tiles": bound,
                "sampled_tiles_lower": bound,
                "classified_tiles": total,
                "decode_tiles_lower": bound,
                "elapsed_th_s": Fraction(
                    total * H, elapsed_duration * 1000),
                "decode_th_s_lower": lower_speed,
            }

        top_bound = None if missing else known_bound
        top_speed = None if missing else Fraction(
            known_bound * H, duration * 1000)
        result = {
            "by_rank": rows,
            "decode_ns": duration,
            "elapsed_ns": elapsed_duration,
            "work_on_each_gpu": all(
                interval_bounds[rank] is not None and
                interval_bounds[rank] > 0 for rank in cards),
            "pool_accepted_work": None,
            "kernel_overlap_ns": None,
            "decode_tiles_lower": top_bound,
            "elapsed_th_s": Fraction(
                sum(classified[rank] for rank in cards) * H,
                elapsed_duration * 1000),
            "decode_th_s_lower": top_speed,
        }
        if mutate is not None:
            mutate(result, len(calls))
        calls.append({
            "cards": cards,
            "decode_ns": decode_ns,
            "elapsed_ns": elapsed_ns,
            "clock_id": clock_id,
            "tiles_per_attempt": tiles_per_attempt,
        })
        return result

    return summarize, calls


class TestWindows436(unittest.TestCase):
    def test_group_sizes_gaps_and_weighted_rates(self):
        for size in (1, 2, 4):
            with self.subTest(size=size):
                cards = {str(i): f"card{i}" for i in range(size)}
                classified = {rank: 20 for rank in cards}
                bounds = {
                    WINDOWS[0]: {rank: 5 for rank in cards},
                    WINDOWS[1]: {rank: 8 for rank in cards},
                }
                stub, calls = make_stub(bounds, classified)

                result = combine(
                    cards,
                    intervals=WINDOWS,
                    elapsed_ns=ELAPSED,
                    clock_id="boot",
                    tiles_per_attempt=3,
                    summarize=stub,
                )

                self.assertEqual(result["decode_ns"], TOTAL_DECODE)
                self.assertEqual(result["elapsed_ns"], 20_000)
                self.assertEqual(result["classified_tiles"], 20 * size)
                self.assertEqual(result["decode_tiles_lower"], 13 * size)
                self.assertEqual(
                    result["decode_th_s_lower"],
                    Fraction(13 * size * H, TOTAL_DECODE * 1000),
                )
                self.assertEqual(
                    result["elapsed_th_s"],
                    Fraction(20 * size * H, 20_000 * 1000),
                )
                self.assertIs(result["work_on_each_gpu"], True)
                self.assertIsNone(result["pool_accepted_work"])
                self.assertIsNone(result["kernel_overlap_ns"])

                for rank in cards:
                    row = result["by_rank"][rank]
                    self.assertEqual(row["classified_tiles"], 20)
                    self.assertEqual(row["decode_tiles_lower"], 13)
                    self.assertEqual(
                        row["decode_th_s_lower"],
                        Fraction(13 * H, TOTAL_DECODE * 1000),
                    )
                    self.assertEqual(
                        row["elapsed_th_s"],
                        Fraction(20 * H, 20_000 * 1000),
                    )
                    self.assertIsInstance(
                        row["decode_th_s_lower"], Fraction)

                self.assertEqual(len(calls), 2)
                for call, window in zip(calls, WINDOWS):
                    self.assertIs(call["cards"], cards)
                    self.assertEqual(call["decode_ns"], window)
                    self.assertEqual(call["elapsed_ns"], ELAPSED)
                    self.assertEqual(call["clock_id"], "boot")
                    self.assertEqual(call["tiles_per_attempt"], 3)

    def test_missing_bound_propagates_without_hiding_other_ranks(self):
        cards = {"0": "a", "1": "b", "2": "c", "3": "d"}
        classified = {rank: 20 for rank in cards}
        bounds = {
            WINDOWS[0]: {"0": 5, "1": 4, "2": 6, "3": 7},
            WINDOWS[1]: {"0": 8, "1": None, "2": 7, "3": 9},
        }
        stub, _ = make_stub(bounds, classified)

        result = combine(
            cards,
            intervals=WINDOWS,
            elapsed_ns=ELAPSED,
            clock_id="boot",
            tiles_per_attempt=1,
            summarize=stub,
        )

        self.assertIsNone(result["by_rank"]["1"]["decode_tiles_lower"])
        self.assertIsNone(result["by_rank"]["1"]["decode_th_s_lower"])
        self.assertEqual(result["by_rank"]["0"]["decode_tiles_lower"], 13)
        self.assertEqual(result["by_rank"]["2"]["decode_tiles_lower"], 13)
        self.assertEqual(result["by_rank"]["3"]["decode_tiles_lower"], 16)
        self.assertEqual(
            result["by_rank"]["3"]["decode_th_s_lower"],
            Fraction(16 * H, TOTAL_DECODE * 1000),
        )
        self.assertIsNone(result["decode_tiles_lower"])
        self.assertIsNone(result["decode_th_s_lower"])
        self.assertIs(result["work_on_each_gpu"], False)
        self.assertEqual(result["classified_tiles"], 80)
        self.assertEqual(
            result["elapsed_th_s"],
            Fraction(80 * H, 20_000 * 1000),
        )

    def test_double_count_above_total_tiles_is_rejected(self):
        cards = {"0": "a", "1": "b"}
        classified = {"0": 10, "1": 100}
        bounds = {
            WINDOWS[0]: {"0": 6, "1": 1},
            WINDOWS[1]: {"0": 5, "1": 1},
        }
        stub, _ = make_stub(bounds, classified)

        with self.assertRaises(ValueError):
            combine(
                cards,
                intervals=WINDOWS,
                elapsed_ns=ELAPSED,
                clock_id="boot",
                tiles_per_attempt=1,
                summarize=stub,
            )

    def test_calendar_volume_and_speed_must_match(self):
        cards = {"0": "a", "1": "b"}
        classified = {"0": 20, "1": 20}
        bounds = {
            WINDOWS[0]: {"0": 5, "1": 6},
            WINDOWS[1]: {"0": 8, "1": 9},
        }

        def change_volume(result, index):
            if index == 1:
                result["by_rank"]["0"]["classified_tiles"] += 1

        def change_speed(result, index):
            if index == 1:
                result["elapsed_th_s"] += Fraction(1, 1000)

        for mutate in (change_volume, change_speed):
            with self.subTest(mutate=mutate.__name__):
                stub, _ = make_stub(bounds, classified, mutate=mutate)
                with self.assertRaises(ValueError):
                    combine(
                        cards,
                        intervals=WINDOWS,
                        elapsed_ns=ELAPSED,
                        clock_id="boot",
                        tiles_per_attempt=1,
                        summarize=stub,
                    )

    def test_interval_validation(self):
        def never(*args, **kwargs):
            raise AssertionError("summarize called for invalid intervals")

        bad = [
            ("empty", [], (1_000, 5_000)),
            ("outside_start", [(500, 2_000)], (1_000, 5_000)),
            ("outside_end", [(2_000, 6_000)], (1_000, 5_000)),
            ("reversed", [(3_000, 1_000)], (1_000, 5_000)),
            ("zero", [(3_000, 3_000)], (1_000, 5_000)),
            ("overlap", [(1_000, 3_000), (2_500, 4_000)],
             (1_000, 5_000)),
            ("unordered", [(3_000, 4_000), (1_000, 2_000)],
             (1_000, 5_000)),
            ("bool", [(True, 2_000)], (1_000, 5_000)),
            ("float", [(1_000.0, 2_000)], (1_000, 5_000)),
            ("bad_elapsed", [(1_000, 2_000)], (5_000, 1_000)),
        ]
        for name, intervals, elapsed_ns in bad:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    combine(
                        {"0": "a"},
                        intervals=intervals,
                        elapsed_ns=elapsed_ns,
                        clock_id="boot",
                        tiles_per_attempt=1,
                        summarize=never,
                    )


if __name__ == "__main__":
    unittest.main()
