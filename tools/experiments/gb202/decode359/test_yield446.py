# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from tools.experiments.gb202.decode359 import timing359

from tools.experiments.gb202.decode359.test_timing359 import sample
from tools.experiments.gb202.decode359.yield446 import summarize


CLOCK = "steady:test"


def worker(base, rank):
    generation = f"{rank+1:032x}"
    return dict(base, generation=generation,
                output=base["output"].replace(base["generation"].encode(), generation.encode()))


def sample_last(done, submit, ack):
    card = sample()
    output = card["output"]
    output = output.replace(
        b"NRESUME1 4 70 50 0",
        f"NRESUME1 4 {done} 50 0".encode(),
    )
    output = output.replace(
        b"NDRAIN2 5 85 50 55 70 90 61440",
        f"NDRAIN2 5 85 50 {submit} {done} {ack} 61440".encode(),
    )
    return dict(card, output=output)


def sample_cancel(ack):
    card = sample(True)
    output = card["output"].replace(
        b"NDRAIN2 5 85 0 0 0 90 0",
        f"NDRAIN2 5 85 0 0 0 {ack} 0".encode(),
    )
    return dict(card, output=output)


def gpu(index, prefixed=False):
    text = f"{index + 1:032x}"
    return "GPU-" + text if prefixed else text


def attach(base, uuid, clock=CLOCK):
    return dict(base, uuid=uuid, clock_id=clock)


def expected_card(base, uuid):
    return {"uuid": uuid, "generation": base["generation"]}


class TestYield446(unittest.TestCase):
    def test_sample_single_rank(self):
        base = sample()
        cards = {"0": attach(base, "GPU-" + gpu(0))}
        expected = {"0": expected_card(base, gpu(0))}
        result = summarize(
            cards, expected=expected, clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result, {
            "by_rank": {"0": timing359.timing(base, revoke_ns=60)},
            "max_outstanding_ns": 10,
            "max_revoke_to_ack_ns": 30,
            "ranks_with_work": ["0"],
        })

    def test_last_ack_and_completion_ranks_differ(self):
        base0 = sample_last(75, 60, 95)
        base1 = worker(sample_last(65, 55, 105), 1)
        cards = {
            "0": attach(base0, gpu(0, prefixed=True)),
            "1": attach(base1, gpu(1)),
        }
        expected = {
            "0": expected_card(base0, gpu(0)),
            "1": expected_card(base1, gpu(1, prefixed=True)),
        }
        result = summarize(
            cards, expected=expected, clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result["by_rank"], {
            "0": timing359.timing(base0, revoke_ns=60),
            "1": timing359.timing(base1, revoke_ns=60),
        })
        self.assertEqual(result["max_outstanding_ns"], 15)
        self.assertEqual(result["max_revoke_to_ack_ns"], 45)
        self.assertEqual(result["ranks_with_work"], ["0", "1"])
        self.assertEqual(
            sum(row["outstanding_ns"]
                for row in result["by_rank"].values()),
            20,
        )
        self.assertEqual(
            sum(row["revoke_to_ack_ns"]
                for row in result["by_rank"].values()),
            80,
        )

    def test_cancellation_before_work(self):
        cancelled = sample(True)
        cards = {"0": attach(cancelled, gpu(0))}
        expected = {"0": expected_card(cancelled, gpu(0))}
        result = summarize(
            cards, expected=expected, clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result["by_rank"], {
            "0": timing359.timing(cancelled, revoke_ns=60),
        })
        self.assertIsNone(
            result["by_rank"]["0"]["grant_to_completion_ns"])
        self.assertEqual(result["ranks_with_work"], [])
        self.assertEqual(result["max_outstanding_ns"], 0)
        self.assertEqual(result["max_revoke_to_ack_ns"], 30)

        cancelled_late = sample_cancel(105)
        active = worker(sample(), 1)
        cards = {
            "0": attach(cancelled_late, gpu(0)),
            "1": attach(active, gpu(1)),
        }
        expected = {
            "0": expected_card(cancelled_late, gpu(0)),
            "1": expected_card(active, gpu(1)),
        }
        result = summarize(
            cards, expected=expected, clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result["by_rank"], {
            "0": timing359.timing(cancelled_late, revoke_ns=60),
            "1": timing359.timing(active, revoke_ns=60),
        })
        self.assertEqual(result["max_outstanding_ns"], 10)
        self.assertEqual(result["max_revoke_to_ack_ns"], 45)
        self.assertEqual(result["ranks_with_work"], ["1"])

    def test_four_ranks_and_explicit_rank_identity(self):
        cards = {
            str(rank): attach(
                worker(sample(), rank), gpu(rank, prefixed=bool(rank % 2)))
            for rank in range(4)
        }
        expected = {
            str(rank): expected_card(
                cards[str(rank)], gpu(rank))
            for rank in range(4)
        }
        result = summarize(
            cards, expected=expected, clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(
            list(result["by_rank"]), ["0", "1", "2", "3"])
        self.assertEqual(
            result["ranks_with_work"], ["0", "1", "2", "3"])
        self.assertEqual(result["max_outstanding_ns"], 10)
        self.assertEqual(result["max_revoke_to_ack_ns"], 30)

        card_rows = [cards[str(rank)] for rank in range(4)]
        expected_rows = [expected[str(rank)] for rank in range(4)]
        with self.assertRaises(ValueError):
            summarize(card_rows, expected=expected_rows, clock_id=CLOCK, revoke_ns=60)

    def test_generation_is_nonzero_unique_and_bound_to_log(self):
        for second in (sample(), worker(sample(), -1), dict(sample(), generation="b"*32)):
            cards = {"0": attach(sample(), gpu(0)), "1": attach(second, gpu(1))}
            expected = {r: expected_card(v, v["uuid"]) for r, v in cards.items()}
            with self.subTest(generation=second["generation"]), self.assertRaises(ValueError):
                summarize(cards, expected=expected, clock_id=CLOCK, revoke_ns=60)

    def test_confirmation_does_not_imply_counted_tiles(self):
        row = attach(sample(), gpu(0))
        row["output"] = row["output"].replace(b"61440", b"0")
        result = summarize({"0": row}, expected={"0": expected_card(row, gpu(0))},
                           clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result["ranks_with_work"], ["0"])
        self.assertEqual(result["by_rank"]["0"]["tiles"], 0)

    def test_no_partial_result_on_bad_last_rank(self):
        cards = {str(r): attach(worker(sample(), r), gpu(r)) for r in range(4)}
        expected = {r: expected_card(v, v["uuid"]) for r, v in cards.items()}
        for bad in ("commands", "output"):
            broken = dict(cards["3"])
            del broken[bad]
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                summarize({**cards, "3": broken}, expected=expected, clock_id=CLOCK, revoke_ns=60)

    def test_wrong_binding_and_repeated_gpu(self):
        def valid_one():
            base = sample()
            card = attach(base, "GPU-" + gpu(0))
            expected = {"0": expected_card(base, gpu(0))}
            return card, expected

        card, expected = valid_one()
        expected["0"]["uuid"] = gpu(1)
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        expected["0"]["generation"] = "b" * 32
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        card["clock_id"] = "other"
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        card["uuid"] = gpu(1)
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        card["uuid"] = "0" * 32
        expected["0"]["uuid"] = "GPU-" + "0" * 32
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        card["uuid"] = "not-a-uuid"
        expected["0"]["uuid"] = "not-a-uuid"
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        del card["uuid"]
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        del expected["0"]["generation"]
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

        card, expected = valid_one()
        with self.assertRaises(ValueError):
            summarize(cards={"0": card}, expected=expected,
                      clock_id="", revoke_ns=60)

        card, expected = valid_one()
        for revoke in (0, -1, True):
            with self.subTest(revoke=revoke):
                with self.assertRaises(ValueError):
                    summarize(cards={"0": card}, expected=expected,
                              clock_id=CLOCK, revoke_ns=revoke)

        base = sample()
        cards = {
            "0": attach(base, "GPU-" + gpu(0)),
            "1": attach(worker(base, 1), gpu(0)),
        }
        expected = {
            "0": expected_card(base, gpu(0)),
            "1": expected_card(cards["1"], gpu(0)),
        }
        with self.assertRaises(ValueError):
            summarize(cards=cards, expected=expected,
                      clock_id=CLOCK, revoke_ns=60)

    def test_incomplete_ranks_and_evidence(self):
        base = sample()
        cards = {
            "0": attach(base, gpu(0)),
            "1": attach(base, gpu(1)),
        }
        expected = {
            "0": expected_card(base, gpu(0)),
            "1": expected_card(base, gpu(1)),
        }
        cases = (
            ({"0": cards["0"]}, expected),
            (cards, {"0": expected["0"]}),
            (cards, {
                "0": expected["0"],
                "1": expected["1"],
                "2": expected_card(base, gpu(2)),
            }),
        )
        for bad_cards, bad_expected in cases:
            with self.subTest(cards=set(bad_cards),
                              expected=set(bad_expected)):
                with self.assertRaises(ValueError):
                    summarize(
                        bad_cards,
                        expected=bad_expected,
                        clock_id=CLOCK,
                        revoke_ns=60,
                    )

        noncontiguous_cards = {
            "0": cards["0"], "2": cards["1"],
        }
        noncontiguous_expected = {
            "0": expected["0"], "2": expected["1"],
        }
        with self.assertRaises(ValueError):
            summarize(
                noncontiguous_cards,
                expected=noncontiguous_expected,
                clock_id=CLOCK,
                revoke_ns=60,
            )

        three_cards = {
            str(rank): attach(sample(), gpu(rank))
            for rank in range(3)
        }
        three_expected = {
            str(rank): expected_card(three_cards[str(rank)], gpu(rank))
            for rank in range(3)
        }
        with self.assertRaises(ValueError):
            summarize(
                three_cards,
                expected=three_expected,
                clock_id=CLOCK,
                revoke_ns=60,
            )

        incomplete = dict(base)
        incomplete["output"] = base["output"].replace(
            f"NPREP1 2 23 {base['generation']}\n".encode(), b"")
        incomplete_card = attach(incomplete, gpu(0))
        with self.assertRaises(ValueError):
            summarize(
                {"0": incomplete_card},
                expected={"0": expected_card(base, gpu(0))},
                clock_id=CLOCK,
                revoke_ns=60,
            )


if __name__ == "__main__":
    unittest.main()
