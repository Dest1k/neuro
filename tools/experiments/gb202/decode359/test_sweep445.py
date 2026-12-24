# SPDX-License-Identifier: MIT
import unittest
from unittest import mock

if __package__:
    from . import common444, kernels359
    from .sweep445 import combine, combine_bound
    from .test_common444 import CLOCK, decode, group, kraken, measure as reference, trace
else:
    import common444
    import kernels359
    from sweep445 import combine, combine_bound
    from test_common444 import CLOCK, decode, group, kraken, measure as reference, trace


def swept(cards, intervals, error=0):
    return combine(
        cards,
        intervals=intervals,
        clock_id=CLOCK,
        decode_error_ns=error,
    )


class TestSweep445(unittest.TestCase):
    def assert_equivalent(self, cards, intervals, error=0):
        expected = reference(cards, intervals, error)
        measured = swept(cards, intervals, error)
        self.assertEqual(measured, expected)
        return measured

    def test_equivalence_and_call_count(self):
        scenarios = []

        gaps = trace(
            decode(0, 200),
            kraken(10, 20),
            kraken(25, 30),
            kraken(55, 70),
            coverage=(0, 200),
        )
        scenarios.append((
            "gaps",
            gaps,
            ((10, 40), (50, 80), (100, 130)),
        ))

        touching = trace(decode(0, 100), kraken(0, 100))
        scenarios.append((
            "touching",
            touching,
            ((10, 40), (40, 70)),
        ))

        common = trace(decode(0, 100))
        for rank, (start, end) in enumerate(
                ((12, 31), (15, 29), (14, 33), (17, 26))):
            common[str(rank)]["events"].extend((
                kraken(start, end),
                kraken(55 + rank, 65 + rank),
            ))
        scenarios.append((
            "all_four",
            common,
            ((10, 40), (50, 80)),
        ))

        original = kernels359.summarize
        for name, cards, intervals in scenarios:
            with self.subTest(name=name):
                calls = []

                def counted(*args, **kwargs):
                    calls.append(1)
                    return original(*args, **kwargs)

                with mock.patch.object(
                        kernels359, "summarize", side_effect=counted):
                    expected = reference(cards, intervals)
                    reference_calls = len(calls)
                    calls.clear()
                    measured = swept(cards, intervals)
                    sweep_calls = len(calls)
                    calls.clear()
                    again = swept(cards, intervals)
                    repeated_calls = len(calls)

                self.assertEqual(measured, expected)
                self.assertEqual(again, expected)
                self.assertEqual(reference_calls, len(intervals))
                self.assertEqual(sweep_calls, 1)
                self.assertEqual(repeated_calls, 1)

        self.assertEqual(
            swept(gaps, ((10, 40), (50, 80), (100, 130))),
            reference(gaps, ((10, 40), (50, 80), (100, 130))),
        )
        self.assertEqual(
            swept(touching, ((10, 40), (40, 70)))["all_four"],
            group(60, 2, 30),
        )
        self.assertEqual(
            swept(common, ((10, 40), (50, 80)))["all_four"],
            group(16, 2, 9),
        )

    def test_incomplete_coverage_and_losses(self):
        cards = trace(
            decode(0, 200), kraken(10, 20), coverage=(0, 200))
        cards["0"]["coverage_ns"] = (0, 45)
        intervals = ((10, 40), (50, 80))
        result = self.assert_equivalent(cards, intervals)
        self.assertIsNone(result["by_rank"]["0"])
        self.assertIsNone(result["all_four"])

        missing = trace(
            decode(0, 200), kraken(10, 20), coverage=(0, 200))
        del missing["2"]
        result = self.assert_equivalent(missing, intervals)
        self.assertIsNone(result["by_rank"]["2"])
        self.assertIsNone(result["all_four"])

        lost = trace(decode(0, 100), kraken(0, 100))
        lost["2"]["lost"] = 1
        result = self.assert_equivalent(
            lost, ((10, 20), (30, 40)))
        self.assertIsNone(result["by_rank"]["2"])
        self.assertIsNone(result["all_four"])
        self.assertEqual(result["by_rank"]["1"], group(20, 2, 10))

    def test_time_errors_and_vanished_narrow_window(self):
        cards = trace(decode(0, 100), kraken(0, 100))
        result = self.assert_equivalent(
            cards, ((10, 14), (20, 40)), error=2)
        self.assertEqual(result["by_rank"]["0"], group(16, 1, 16))
        self.assertEqual(result["all_four"], group(16, 1, 16))
        self.assertEqual(result["decode_ns"], 24)

        cards = trace(decode(0, 100), kraken(0, 100))
        cards["1"]["error_ns"] = 3
        result = self.assert_equivalent(
            cards, ((10, 30), (40, 60)), error=1)
        self.assertEqual(result["all_four"], group(36, 2, 18))
        self.assertEqual(result["decode_ns"], 40)

    def test_empty_data(self):
        cards = trace()
        result = self.assert_equivalent(
            cards, ((10, 40), (50, 80)))
        self.assertEqual(result["by_rank"]["0"], group(0, 0, 0))
        self.assertEqual(result["all_four"], group(0, 0, 0))

    def test_four_way_coincidence_is_distinct(self):
        cards = trace(decode(10, 90), kraken(25, 40))
        cards["3"]["events"] = [decode(35, 75), kraken(40, 50)]
        result = self.assert_equivalent(cards, ((10, 90),))
        self.assertEqual(result["by_rank"]["0"], group(15, 1, 15))
        self.assertEqual(result["by_rank"]["3"], group(10, 1, 10))
        self.assertEqual(result["all_four"], group(0, 0, 0))

    def test_bound_and_stale_rank(self):
        cards = trace(decode(0, 100), kraken(0, 100))
        expected = {r: {k: row[k] for k in ("uuid", "decode_context", "kraken_context")}
                    for r, row in cards.items()}
        kwargs = dict(expected=expected, intervals=((10, 30), (30, 60)),
                      clock_id=CLOCK, decode_error_ns=2)

        def compare():
            result = combine_bound(cards, **kwargs)
            self.assertEqual(result, common444.combine_bound(cards, **kwargs))
            return result

        self.assertEqual(compare()["all_four"], group(42, 2, 26))
        cards["0"], cards["1"] = cards["1"], cards["0"]
        self.assertIsNone(compare()["all_four"])
        cards["0"], cards["1"] = cards["1"], cards["0"]
        expected["3"]["kraken_context"] = "previous"
        stale = compare()
        self.assertIsNone(stale["all_four"])
        self.assertIsNone(stale["by_rank"]["3"])
        self.assertEqual(stale["by_rank"]["2"], group(42, 2, 26))
        expected["3"]["uuid"] = expected["1"]["uuid"]
        with self.assertRaises(ValueError):
            combine_bound(cards, **kwargs)

    def test_interval_validation_matches(self):
        cards = trace()
        invalid = [
            ("empty", ()),
            ("not_sequence", None),
            ("zero", ((10, 10),)),
            ("reversed", ((20, 10),)),
            ("pair_length", ((10, 20, 30),)),
            ("overlap", ((10, 30), (20, 40))),
            ("unordered", ((30, 40), (10, 20))),
            ("bool", ((True, 20),)),
            ("float", ((10.0, 20),)),
            ("negative", ((-1, 20),)),
            ("limit", ((0, 1 << 63),)),
        ]
        for name, intervals in invalid:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    reference(cards, intervals)
                with self.assertRaises(ValueError):
                    swept(cards, intervals)
        with self.assertRaises(ValueError):
            reference(cards, ((10, 20),), error=True)
        with self.assertRaises(ValueError):
            swept(cards, ((10, 20),), error=True)


if __name__ == "__main__":
    unittest.main()
