# SPDX-License-Identifier: MIT
import copy
import unittest

if __package__:
    from .common444 import combine, combine_bound
else:
    from common444 import combine, combine_bound


CLOCK = "boot:monotonic"
DECODE_CONTEXT = "proc1:ctx2"
KRAKEN_CONTEXT = "proc3:ctx4"


def decode(a, b):
    return ("decode", DECODE_CONTEXT, a, b)


def kraken(a, b):
    return ("kraken", KRAKEN_CONTEXT, a, b)


def trace(*events, coverage=(0, 100), error=0, lost=0):
    return {
        str(i): {
            "uuid": f"GPU-{i + 1:032x}",
            "clock_id": CLOCK,
            "decode_context": DECODE_CONTEXT,
            "kraken_context": KRAKEN_CONTEXT,
            "coverage_ns": coverage,
            "error_ns": error,
            "lost": lost,
            "events": list(events),
        }
        for i in range(4)
    }


def measure(cards, intervals, error=0):
    return combine(
        cards,
        intervals=intervals,
        clock_id=CLOCK,
        decode_error_ns=error,
    )


def group(lower, positive, max_len):
    return {
        "lower_ns": lower,
        "positive_windows": positive,
        "max_len_ns": max_len,
    }


def all_ranks(value):
    return {str(i): value for i in range(4)}


class TestCommon444(unittest.TestCase):
    def test_gaps_window_boundaries_and_positive_windows(self):
        cards = trace(
            decode(0, 200),
            kraken(10, 20),
            kraken(25, 30),
            kraken(55, 70),
            coverage=(0, 200),
        )
        result = measure(
            cards, ((10, 40), (50, 80), (100, 130)))
        expected = group(30, 2, 15)
        self.assertEqual(result, {
            "by_rank": all_ranks(expected),
            "all_four": expected,
            "decode_ns": 90,
        })

    def test_adjacent_windows_are_not_merged(self):
        cards = trace(decode(0, 100), kraken(0, 100))
        result = measure(cards, ((10, 40), (40, 70)))
        expected = group(60, 2, 30)
        self.assertEqual(result, {
            "by_rank": all_ranks(expected),
            "all_four": expected,
            "decode_ns": 60,
        })

    def test_per_rank_work_is_not_four_way_coincidence(self):
        cards = trace(decode(10, 90), kraken(25, 40))
        cards["3"]["events"] = [decode(35, 75), kraken(40, 50)]
        result = measure(cards, ((10, 90),))
        self.assertEqual(result["by_rank"]["0"], group(15, 1, 15))
        self.assertEqual(result["by_rank"]["1"], group(15, 1, 15))
        self.assertEqual(result["by_rank"]["2"], group(15, 1, 15))
        self.assertEqual(result["by_rank"]["3"], group(10, 1, 10))
        self.assertEqual(result["all_four"], group(0, 0, 0))
        self.assertIsNotNone(result["all_four"])
        self.assertEqual(result["decode_ns"], 80)

    def test_valid_empty_trace_is_not_none(self):
        cards = trace()
        result = measure(cards, ((10, 40), (50, 80)))
        expected = group(0, 0, 0)
        self.assertEqual(result, {
            "by_rank": all_ranks(expected),
            "all_four": expected,
            "decode_ns": 60,
        })
        self.assertIsNotNone(result["all_four"])

    def test_incomplete_evidence_propagates_none(self):
        cards = trace(
            decode(0, 200), kraken(10, 20), coverage=(0, 200))
        cards["0"]["coverage_ns"] = (0, 45)
        result = measure(cards, ((10, 40), (50, 80)))
        expected = group(10, 1, 10)
        self.assertIsNone(result["by_rank"]["0"])
        self.assertEqual(result["by_rank"]["1"], expected)
        self.assertEqual(result["by_rank"]["2"], expected)
        self.assertEqual(result["by_rank"]["3"], expected)
        self.assertIsNone(result["all_four"])
        self.assertEqual(result["decode_ns"], 60)

        missing = trace(decode(0, 200), kraken(10, 20),
                        coverage=(0, 200))
        del missing["2"]
        result = measure(missing, ((10, 40), (50, 80)))
        self.assertIsNone(result["by_rank"]["2"])
        self.assertEqual(result["by_rank"]["0"], expected)
        self.assertIsNone(result["all_four"])

    def test_decode_and_card_uncertainty(self):
        cards = trace(decode(10, 80), kraken(10, 80))
        result = measure(cards, ((10, 80),), error=2)
        expected = group(66, 1, 66)
        self.assertEqual(result, {
            "by_rank": all_ranks(expected),
            "all_four": expected,
            "decode_ns": 70,
        })

        cards = trace(decode(20, 42), kraken(40, 70))
        cards["1"]["error_ns"] = 2
        result = measure(cards, ((10, 90),))
        expected = group(2, 1, 2)
        self.assertEqual(result["by_rank"]["0"], expected)
        self.assertEqual(result["by_rank"]["1"], group(0, 0, 0))
        self.assertEqual(result["by_rank"]["2"], expected)
        self.assertEqual(result["by_rank"]["3"], expected)
        self.assertEqual(result["all_four"], group(0, 0, 0))
        self.assertEqual(result["decode_ns"], 80)

    def test_partial_common_duration_across_two_windows(self):
        cards = trace(decode(0, 100))
        for rank, (start, end) in enumerate(((12, 31), (15, 29), (14, 33), (17, 26))):
            cards[str(rank)]["events"].extend((
                kraken(start, end), kraken(55 + rank, 65 + rank),
            ))
        # Common ranges [17, 26) and [58, 65) are shorter than every rank.
        result = measure(cards, ((10, 40), (50, 80)))
        self.assertEqual(result["all_four"], group(16, 2, 9))
        self.assertTrue(all(v["lower_ns"] > 16 for v in result["by_rank"].values()))
        self.assertEqual(result["decode_ns"], 60)

    def test_loss_or_wrong_clock_invalidates_only_affected_rank_and_join(self):
        for key, value in (("lost", 1), ("clock_id", "other")):
            with self.subTest(key=key):
                cards = trace(decode(0, 100), kraken(0, 100))
                cards["2"][key] = value
                result = measure(cards, ((10, 20), (30, 40)))
                self.assertIsNone(result["by_rank"]["2"])
                self.assertIsNone(result["all_four"])
                self.assertEqual(result["by_rank"]["1"], group(20, 2, 10))

    def test_independent_mapping_before_aggregation(self):
        cards = trace(decode(0, 100), kraken(0, 100))
        expected = {r: {k: row[k] for k in ("uuid", "decode_context", "kraken_context")}
                    for r, row in cards.items()}
        kwargs = dict(expected=expected, intervals=((10, 30), (40, 60)),
                      clock_id=CLOCK, decode_error_ns=0)
        self.assertEqual(combine_bound(cards, **kwargs)["all_four"], group(40, 2, 20))
        # Durations alone cannot reveal an exchange of two GPU identities.
        cards["0"], cards["1"] = cards["1"], cards["0"]
        swapped = combine_bound(cards, **kwargs)
        self.assertIsNone(swapped["all_four"])
        self.assertIsNone(swapped["by_rank"]["1"])
        self.assertEqual(swapped["by_rank"]["2"], group(40, 2, 20))
        cards["0"], cards["1"] = cards["1"], cards["0"]
        expected["3"]["decode_context"] = "unrelated"
        self.assertIsNone(combine_bound(cards, **kwargs)["all_four"])
        expected["3"]["uuid"] = expected["1"]["uuid"]
        with self.assertRaises(ValueError):
            combine_bound(cards, **kwargs)

    def test_interval_validation(self):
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
                    measure(cards, intervals)
        with self.assertRaises(ValueError):
            measure(cards, ((10, 20),), error=True)

    def test_only_aggregate_results_are_returned(self):
        base = 10_000_000
        cards = trace(
            decode(base, base + 200),
            kraken(base + 10, base + 20),
            kraken(base + 25, base + 30),
            coverage=(base, base + 200),
        )
        intervals = (
            (base + 10, base + 40),
            (base + 50, base + 80),
        )
        cards_before = copy.deepcopy(cards)
        result = measure(cards, intervals)

        self.assertEqual(cards, cards_before)
        self.assertEqual(
            set(result), {"by_rank", "all_four", "decode_ns"})
        expected = group(15, 1, 10)
        self.assertEqual(result, {
            "by_rank": all_ranks(expected),
            "all_four": expected,
            "decode_ns": 60,
        })
        for value in result["by_rank"].values():
            self.assertEqual(
                set(value),
                {"lower_ns", "positive_windows", "max_len_ns"},
            )
        self.assertEqual(
            set(result["all_four"]),
            {"lower_ns", "positive_windows", "max_len_ns"},
        )

        absolute = {cards["0"]["coverage_ns"][0],
                    cards["0"]["coverage_ns"][1]}
        for card in cards.values():
            absolute.update(card["coverage_ns"])
            for _, _, a, b in card["events"]:
                absolute.update((a, b))
        for pair in intervals:
            absolute.update(pair)

        def leaves(value):
            if type(value) is dict:
                for inner in value.values():
                    yield from leaves(inner)
            else:
                yield value

        for value in leaves(result):
            self.assertIs(type(value), int)
            self.assertNotIn(value, absolute)
        rendered = repr(result)
        self.assertNotIn("GPU-", rendered)
        self.assertNotIn(DECODE_CONTEXT, rendered)
        self.assertNotIn(KRAKEN_CONTEXT, rendered)


if __name__ == "__main__":
    unittest.main()
