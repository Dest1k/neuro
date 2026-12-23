"""Synthetic load-model tests. No real demand rows or pool results."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from load_model import (
    Demand,
    Miner,
    Observation,
    evaluate,
    free_gaps,
    peak_concurrency,
    required_ratio,
    scale_demand,
    useful_free_ns,
)


def rows():
    return [Demand(100, 200, "agent-a"), Demand(150, 250, "agent-b"),
            Demand(500, 600, "agent-a")]


def timed_rows():
    return [Demand(row.start_ns * 1_000_000, row.end_ns * 1_000_000, row.series)
            for row in rows()]


OBS = Observation(0, 1_000_000_000)


class Intervals(unittest.TestCase):
    def test_free_gaps_and_concurrency(self):
        observation = [Observation(0, 1000)]
        self.assertEqual(free_gaps(observation, rows()), [(0, 100), (250, 500), (600, 1000)])
        self.assertEqual(useful_free_ns(free_gaps(observation, rows()), 75), 525)
        self.assertEqual(peak_concurrency(rows()), 2)
        with self.assertRaises(ValueError):
            free_gaps(observation, [Demand(900, 1100, "agent-a")])

    def test_single_pass_sources_match_lists(self):
        windows = [Observation(900, 1000), Observation(0, 400), Observation(380, 700)]
        requests = [Demand(910, 990, "agent-c"), *reversed(rows())]
        miner = Miner(1, resume_ns=75)
        self.assertEqual(free_gaps(iter(windows), iter(requests)),
                         [(0, 100), (250, 500), (600, 700), (900, 910), (990, 1000)])
        for factor in [(1, 1), (3, 2), (2, 1), (3, 1)]:
            with self.subTest(factor=factor):
                self.assertEqual(scale_demand(iter(windows), iter(requests), *factor),
                                 scale_demand(windows, requests, *factor))
                actual = evaluate(iter(windows), iter(requests), miner, miner, scale=factor)
                self.assertEqual(actual, evaluate(windows, requests, miner, miner, scale=factor))
                self.assertEqual((actual["request_count"], actual["peak_concurrency"],
                                  actual["calendar_ns"], actual["busy_ns"]), (4, 2, 800, 330))

    def test_iterators_cannot_hide_unobserved_requests(self):
        windows = [Observation(0, 300), Observation(500, 700)]
        for invalid in [Demand(299, 501, "a"), Demand(400, 450, "b"),
                        Demand(700, 701, "c"), object()]:
            with self.subTest(row=invalid), self.assertRaises(ValueError):
                evaluate(iter(windows), iter([*rows(), invalid]), Miner(1), Miner(1))
        self.assertEqual(free_gaps(iter([]), iter([])), [])
        with self.assertRaises(ValueError):
            free_gaps(iter([]), iter(rows()))
        with self.assertRaises(ValueError):
            scale_demand(iter([OBS, object()]), iter([]), 1, 1)

    def test_compression_moves_idle_time_to_tail(self):
        miner = Miner(1, resume_ns=75_000_000)
        for factor, useful in [((1, 1), 525_000_000), ((3, 2), 533_333_333),
                               ((2, 1), 550_000_000), ((3, 1), 566_666_667)]:
            with self.subTest(factor=factor):
                result = evaluate([OBS], timed_rows(), miner, miner, scale=factor)
                self.assertEqual((result["request_count"], result["peak_concurrency"],
                                  result["busy_ns"]), (3, 2, 250_000_000))
                self.assertEqual(result["miners"]["neuro"]["useful_free_ns"], useful)

    def test_scaling_preserves_block_shape(self):
        observation = [Observation(0, 1000)]
        original, delta = scale_demand(observation, rows(), 1, 1)
        self.assertEqual(original, rows())
        self.assertEqual(delta, 0)
        one_and_half, delta = scale_demand(observation, rows(), 3, 2)
        self.assertEqual([(row.start_ns, row.end_ns) for row in one_and_half],
                         [(67, 167), (117, 217), (384, 484)])
        self.assertEqual(peak_concurrency(one_and_half), 2)
        self.assertEqual(delta, Fraction(1, 3))
        doubled, _ = scale_demand(observation, rows(), 2, 1)
        self.assertEqual([(row.start_ns, row.end_ns) for row in doubled],
                         [(50, 150), (100, 200), (325, 425)])
        self.assertEqual(peak_concurrency(doubled), 2)
        self.assertEqual([row.series for row in doubled], ["agent-a", "agent-b", "agent-a"])
        tripled, delta = scale_demand(observation, rows(), 3, 1)
        self.assertEqual([(row.start_ns, row.end_ns) for row in tripled],
                         [(33, 133), (83, 183), (266, 366)])
        self.assertEqual(delta, Fraction(1, 3))
        with self.assertRaises(ValueError):
            scale_demand(observation, rows(), 0, 1)


class Calendar(unittest.TestCase):
    def test_calendar_work_and_yield_is_not_double_counted(self):
        miner = Miner(active_rate=10, resume_ns=75_000_000, retained=Fraction(98, 100),
                      busy_rate=1, yield_ns=10, accepted_shares=2)
        result = evaluate([OBS], timed_rows(), miner, miner,
                          max_yield_ns=50, min_confirmations=2)
        self.assertEqual(result["calendar_ns"], 1_000_000_000)
        self.assertEqual(result["busy_ns"], 250_000_000)
        self.assertEqual(result["miners"]["neuro"]["useful_free_ns"], 525_000_000)
        self.assertEqual(result["miners"]["neuro"]["retained_work"], Fraction(539, 100))
        self.assertEqual(result["miners"]["neuro"]["calendar_rate"], Fraction(539, 100))
        self.assertTrue(result["miners"]["neuro"]["quality_ok"])
        late = Miner(active_rate=10, resume_ns=75_000_000, retained=Fraction(98, 100),
                     busy_rate=1, yield_ns=100, accepted_shares=2)
        changed = evaluate([OBS], timed_rows(), late, late,
                           max_yield_ns=50, min_confirmations=2)
        self.assertEqual(changed["miners"]["neuro"]["retained_work"],
                         result["miners"]["neuro"]["retained_work"])
        self.assertFalse(changed["miners"]["neuro"]["service_ok"])

    def test_scaled_model_has_no_actual_confirmations(self):
        base = Miner(active_rate=10, resume_ns=75_000_000, retained=Fraction(98, 100), busy_rate=1)
        result = evaluate([OBS], timed_rows(), base, base, scale=(2, 1),
                          min_confirmations=1)
        self.assertEqual(result["miners"]["neuro"]["useful_free_ns"], 550_000_000)
        self.assertEqual(result["miners"]["neuro"]["retained_work"], Fraction(1127, 200))
        self.assertIsNone(result["miners"]["neuro"]["confirmations_ok"])
        actual = Miner(active_rate=10, accepted_shares=1)
        with self.assertRaises(ValueError):
            evaluate([OBS], timed_rows(), actual, actual, scale=(2, 1))

    def test_profiles_are_reported_separately(self):
        base = Miner(active_rate=10, resume_ns=75_000_000, retained=1, busy_rate=1)
        work = evaluate([OBS], timed_rows(), base, base, profile="work")
        night = evaluate([OBS], timed_rows(), base, base, profile="night")
        self.assertEqual(work["profile"], "work")
        self.assertEqual(night["profile"], "night")
        self.assertEqual(work["miners"], night["miners"])


class Parity(unittest.TestCase):
    def test_ratio_with_fee_and_busy_contribution(self):
        neuro = Miner(active_rate=0, retained=1, busy_rate=1)
        srb = Miner(active_rate=100, retained=Fraction(98, 100), busy_rate=2)
        got = required_ratio(neuro, srb, 600, 500, 100)
        self.assertEqual(got, Fraction(6137, 7500))
        self.assertIsNone(required_ratio(neuro, srb, 0, 500, 0))
        self.assertEqual(required_ratio(neuro, srb, 0, 0, 0), 0)
        ahead = Miner(active_rate=0, retained=1, busy_rate=2)
        behind = Miner(active_rate=1, retained=1, busy_rate=0)
        self.assertEqual(required_ratio(ahead, behind, 100, 100, 100), 0)
        zero = Miner(active_rate=0)
        self.assertIsNone(required_ratio(neuro, zero, 1, 1, 0))

    def test_validation(self):
        for args in ((0, 0), (0, True)):
            with self.assertRaises(ValueError):
                Observation(*args)
        with self.assertRaises(ValueError):
            Demand(1, 1, "agent")
        with self.assertRaises(ValueError):
            Demand(1, 2, "")
        with self.assertRaises(ValueError):
            Miner("5")
        with self.assertRaises(ValueError):
            Miner(1, retained=0)
        with self.assertRaises(ValueError):
            Miner(1, retained=True)
        with self.assertRaises(ValueError):
            Miner(1, resume_ns=True)
        with self.assertRaises(ValueError):
            evaluate([], [], Miner(1), Miner(1))
        with self.assertRaises(ValueError):
            evaluate([Observation(0, 1)], [], Miner(1), Miner(1), profile="")


if __name__ == "__main__":
    unittest.main()
