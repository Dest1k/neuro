# SPDX-License-Identifier: MIT
"""Synthetic device traces only. No driver, GPU, inference or pool."""
from itertools import permutations
import random
import unittest

if __package__:
    from .kernels359 import summarize
    from .bound370 import summarize_bound
else:
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from kernels359 import summarize
    from bound370 import summarize_bound


def decode(a, b):
    return ("decode", "proc1:ctx2", a, b)


def kraken(a, b):
    return ("kraken", "proc3:ctx4", a, b)


def trace(*events):
    return {str(i): dict(uuid=f"GPU-{i+1:032x}", clock_id="boot:monotonic",
                         decode_context="proc1:ctx2", kraken_context="proc3:ctx4",
                         coverage_ns=(0, 100), error_ns=0, lost=0, events=list(events))
            for i in range(4)}


def measure(cards, error=0):
    return summarize(cards, decode_ns=(10, 90), decode_error_ns=error,
                     clock_id="boot:monotonic")


class SourceBinding(unittest.TestCase):
    def setUp(self):
        self.expected = {str(i): dict(uuid=f"GPU-{i+1:032x}",
                                      decode_context="proc1:ctx2",
                                      kraken_context="proc3:ctx4") for i in range(4)}
        self.cards = trace(decode(10, 90), kraken(10, 12), kraken(13, 15))

    def bound(self):
        return summarize_bound(self.cards, expected=self.expected, decode_ns=(10, 90),
                               decode_error_ns=0, clock_id="boot:monotonic")

    def test_swap_invisible_after_reduction(self):
        before = measure(self.cards)
        self.assertEqual(self.bound(), before)
        self.assertEqual(before["all_four"]["intervals_ns"], [(10, 12), (13, 15)])
        self.assertEqual(before["all_four"]["lower_ns"], 4)
        a, b = self.cards["0"], self.cards["1"]
        a["uuid"], b["uuid"] = b["uuid"], a["uuid"]
        self.assertEqual(measure(self.cards), before)
        checked = self.bound()
        self.assertEqual(set(checked["unknown"]), {"0", "1"})
        self.assertEqual(checked["by_rank"]["2"]["lower_ns"], 4)
        self.assertIsNone(checked["all_four"])

    def test_consistent_but_wrong_context(self):
        card = self.cards["2"]
        card["decode_context"] = "other"
        card["events"][0] = ("decode", "other", 10, 90)
        self.assertEqual(measure(self.cards)["all_four"]["lower_ns"], 4)
        self.assertIsNone(self.bound()["all_four"])
        self.assertIsNone(self.bound()["by_rank"]["2"])

    def test_tp4_permutations_and_coverage(self):
        source = self.cards
        for perm in permutations(source):
            for mask in range(16):
                with self.subTest(perm=perm, mask=mask):
                    self.cards = {str(i): source[r] for i, r in enumerate(perm)
                                  if mask & (1 << i)}
                    valid = {r for r in self.cards if self.cards[r] is source[r]}
                    x = self.bound()
                    self.assertEqual({r for r, v in x["by_rank"].items() if v}, valid)
                    self.assertEqual(x["all_four"] is not None, len(valid) == 4)
                    for r in valid:
                        self.assertEqual(x["by_rank"][r]["intervals_ns"], [(10, 12), (13, 15)])

    def test_partial_and_stale(self):
        stale = measure(self.cards)
        stale["by_rank"]["3"] = None
        with self.assertRaises(ValueError):
            summarize_bound(stale, expected=self.expected, decode_ns=(10, 90),
                            decode_error_ns=0, clock_id="boot:monotonic")
        self.cards["3"] = None
        del self.expected["1"]
        x = self.bound()
        self.assertEqual(set(x["unknown"]), {"1", "3"})
        self.assertIsNone(x["all_four"])

    def test_aliases_are_checked_before_filtering(self):
        self.cards["1"]["uuid"] = "00000000-0000-0000-0000-000000000001"
        del self.expected["1"]
        with self.assertRaises(ValueError):
            self.bound()


class Kernels359(unittest.TestCase):
    def test_tp4_clips_and_merges_duplicates_and_streams(self):
        cards = trace(decode(45, 99), decode(2, 55), kraken(5, 35), kraken(5, 35),
                      kraken(20, 45), kraken(50, 95))
        cards["2"]["events"] = [decode(1, 96), kraken(25, 68)]
        x = measure(cards)
        self.assertEqual(x["by_rank"]["1"]["intervals_ns"], [(10, 45), (50, 90)])
        self.assertEqual(x["by_rank"]["1"]["lower_ns"], 75)
        self.assertEqual(x["all_four"], dict(intervals_ns=[(25, 45), (50, 68)],
                                             lower_ns=38, upper_ns=38))

    def test_individual_positives_need_not_coincide(self):
        cards = trace(decode(10, 90), kraken(25, 40))
        cards["3"]["events"] = [decode(35, 75), kraken(40, 50)]
        x = measure(cards)
        self.assertTrue(all(r["lower_ns"] > 0 for r in x["by_rank"].values()))
        self.assertEqual(x["all_four"]["upper_ns"], 0)

    def test_exclude_noncompute_and_touching_endpoints(self):
        cards = trace(decode(20, 40), kraken(40, 60), ("padding", "proc1:ctx2", 40, 60),
                      ("memcpy", "proc3:ctx4", 20, 90), ("memset", "proc3:ctx4", 20, 30),
                      ("communication", "proc1:ctx2", 39, 61), ("prefill", "proc1:ctx2", 45, 55))
        self.assertEqual(measure(cards)["all_four"]["upper_ns"], 0)
        self.assertEqual(measure(trace())["all_four"]["upper_ns"], 0)

    def test_clock_error_erodes_before_union(self):
        cards = trace(decode(5, 35), decode(35, 96), kraken(2, 95))
        for row in cards.values():
            row["error_ns"] = 2
        x = measure(cards, error=3)
        self.assertEqual(x["all_four"], dict(intervals_ns=[(13, 33), (37, 87)],
                                             lower_ns=70, upper_ns=86))

    def test_uncertain_coincidence_has_positive_upper_only(self):
        cards = trace(decode(20, 42), kraken(40, 70))
        cards["1"]["error_ns"] = 2
        x = measure(cards)
        self.assertEqual(x["by_rank"]["1"]["upper_ns"], 6)
        self.assertEqual(x["all_four"], dict(intervals_ns=[], lower_ns=0, upper_ns=2))

    def test_gap_loss_context_or_clock_makes_one_unknown(self):
        for change in (dict(lost=1), dict(lost=None), dict(lost=False),
                       dict(coverage_ns=(11, 99)), dict(coverage_ns=(9, 91), error_ns=2),
                       dict(uuid=None), dict(clock_id="boottime"), dict(error_ns=None),
                       dict(decode_context=None), dict(kraken_context="proc1:ctx2"),
                       dict(events=None), dict(events=[decode(42, 42)]),
                       dict(events=[("kraken", "foreign", 21, 33)]),
                       dict(events=[("unknown", "proc1:ctx2", 25, 39)])):
            cards = trace(decode(20, 40), kraken(30, 60))
            cards["0"].update(change)
            with self.subTest(change=change):
                result = measure(cards)
                self.assertIsNone(result["by_rank"]["0"])
                self.assertEqual(result["by_rank"]["1"]["lower_ns"], 10)
                self.assertIsNone(result["all_four"])
                self.assertEqual(set(result["unknown"]), {"0"})

    def test_no_aliasing_or_interpolation(self):
        cards = trace(decode(31, 40), kraken(30, 55))
        del cards["2"]
        self.assertIsNone(measure(cards)["all_four"])
        cards["3"]["uuid"] = "00000000-0000-0000-0000-000000000001"
        with self.assertRaises(ValueError):
            measure(cards)
        with self.assertRaises(ValueError):
            measure(trace(), error=True)

    def test_discrete_reference(self):
        rng = random.Random(359)
        for _ in range(50):
            cards = trace()
            common = set(range(10, 90))
            for row in cards.values():
                for source in (decode, kraken):
                    ticks = set()
                    for _ in range(8):
                        a = rng.randrange(95)
                        b = min(100, a + rng.randint(1, 14))
                        row["events"].append(source(a, b))
                        ticks.update(range(a, b))
                    common &= ticks
            x = measure(cards)["all_four"]
            self.assertEqual(x["lower_ns"], len(common))
            self.assertEqual({i for a, b in x["intervals_ns"] for i in range(a, b)}, common)


if __name__ == "__main__":
    unittest.main()
