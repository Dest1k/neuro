# SPDX-License-Identifier: MIT
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from tools.experiments.gb202.decode359 import publish359, yield446
from tools.experiments.gb202.decode359 import test_publish359 as fixture
from tools.experiments.gb202.decode359.test_timing359 import sample
from tools.experiments.gb202.decode359.fanout449 import summarize


CLOCK = "steady:test"


def generate(rank):
    return chr(ord("a") + rank) * 32


def rank_sample(rank, seen=None):
    card = sample()
    generation = generate(rank)
    grant = 41 + 2 * rank
    hold = 80 + 2 * rank
    admit = grant + 9
    submit = grant + 14
    done = grant + 29
    seen_ns = hold + 5 if seen is None else seen
    ack = hold + 10
    output = card["output"].replace(b"a" * 32, generation.encode())
    output = output.replace(
        b"NRESUME1 4 70 50 0",
        f"NRESUME1 4 {done} {admit} 0".encode(),
    )
    output = output.replace(
        b"NDRAIN2 5 85 50 55 70 90 61440",
        (f"NDRAIN2 5 {seen_ns} {admit} {submit} {done} "
         f"{ack} 61440").encode(),
    )
    commands = dict(card["commands"])
    commands[4] = (grant, grant + 1, 1)
    commands[5] = (hold, hold + 1, 0)
    return dict(card, generation=generation, output=output,
                commands=commands)


def gpu_id(rank, prefixed=False):
    text = f"{rank + 1:032x}"
    return "GPU-" + text if prefixed else text


def maps(rank0_seen=None):
    cards, expected = {}, {}
    for rank in range(4):
        base = rank_sample(
            rank, seen=rank0_seen if rank == 0 else None)
        cards[str(rank)] = dict(
            base,
            uuid=gpu_id(rank, prefixed=bool(rank % 2)),
            clock_id=CLOCK,
        )
        expected[str(rank)] = {
            "uuid": gpu_id(rank),
            "generation": base["generation"],
        }
    return cards, expected


def chosen(cards, expected, width):
    active = tuple(str(rank) for rank in range(width))
    return (
        {rank: cards[rank] for rank in active},
        {rank: expected[rank] for rank in active},
    )


def writes_for(width):
    writes = []
    for rank in range(4):
        grant = 41 + 2 * rank
        writes.append(publish359.Write(
            rank, 1 if rank < width else 0, False,
            grant, grant + 1, 4))
    for rank in range(4):
        hold = 80 + 2 * rank
        writes.append(publish359.Write(rank, 0, True, hold, hold + 1, 5))
    return tuple(writes)


class TestFanout449(unittest.TestCase):
    def test_real_publisher_with_synthetic_writers(self):
        gens = tuple(generate(i) for i in range(4))
        now = fixture.NOW
        workers = tuple(fixture.Writer() for _ in range(4))
        pulse = publish359.Publisher(
            replace(fixture.PLAN, width=4), workers, gens,
            clock=lambda: now, armed=lambda op, stop: True, close_all=self.fail)
        lines = tuple(f"NPREP1 2 {now - fixture.MS} {g}\n".encode() for g in gens)
        warm = tuple((fixture.hold(2, 980, g),) for g in gens)
        self.assertEqual(pulse.publish(fixture.SAMPLE, lines, warm).duty, (1, 1, 1, 1))
        revoke = now + 50
        now = revoke + 10
        pulse.revoke()
        cards, expected = maps()
        for i, gen in enumerate(gens):
            # Cancelled before admission. Only a closing drain confirms this.
            first, last = pulse.writes[i], pulse.writes[4+i]
            commands = {2: (warm[i][0].sent_ns, warm[i][0].sent_ns, 0)}
            for write in (first, last):
                commands[write.sequence] = (write.begin_ns, write.end_ns, write.duty)
            drain = f"NDRAIN2 4 {now+i} 0 0 0 {now+i+2} 0 {gen}\n".encode()
            cards[str(i)].update(commands=commands, output=warm[i][0].ack + lines[i] + drain)
        result = summarize(pulse.writes, cards, expected=expected, clock_id=CLOCK, revoke_ns=revoke)
        self.assertEqual(result["ranks_with_work"], [])
        self.assertEqual(result["max_revoke_to_ack_ns"], 15)
        for i, row in result["by_rank"].items():
            parts = (row["revoke_to_send_ns"], row["send_to_seen_ns"], row["seen_to_ack_ns"])
            self.assertEqual(parts, (10, int(i), 2))
            self.assertEqual(sum(parts), row["revoke_to_ack_ns"])

    def test_widths_preserve_yield_maxima(self):
        for width in (1, 2, 4):
            with self.subTest(width=width):
                cards, expected = maps()
                writes = writes_for(width)
                result = summarize(
                    writes, cards, expected=expected,
                    clock_id=CLOCK, revoke_ns=60)
                selected, reference = chosen(cards, expected, width)
                base = yield446.summarize(
                    selected, expected=reference,
                    clock_id=CLOCK, revoke_ns=60)
                self.assertEqual(
                    set(result), set(base))
                self.assertEqual(
                    result["max_outstanding_ns"],
                    base["max_outstanding_ns"],
                )
                self.assertEqual(
                    result["max_revoke_to_ack_ns"],
                    base["max_revoke_to_ack_ns"],
                )
                self.assertEqual(
                    result["ranks_with_work"],
                    base["ranks_with_work"],
                )
                self.assertEqual(
                    set(result["by_rank"]), set(base["by_rank"]))
                for rank, row in base["by_rank"].items():
                    expected_row = dict(
                        row,
                        revoke_to_send_ns=20 + 2 * int(rank),
                        send_to_seen_ns=5,
                        seen_to_ack_ns=5,
                    )
                    self.assertEqual(
                        result["by_rank"][rank], expected_row)

    def test_observation_can_precede_send_return(self):
        cards, expected = maps(rank0_seen=80)
        writes = writes_for(1)
        result = summarize(
            writes, cards, expected=expected,
            clock_id=CLOCK, revoke_ns=60)
        selected, reference = chosen(cards, expected, 1)
        base = yield446.summarize(
            selected, expected=reference,
            clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(
            result["by_rank"]["0"],
            dict(
                base["by_rank"]["0"],
                revoke_to_send_ns=20,
                send_to_seen_ns=0,
                seen_to_ack_ns=10,
            ),
        )
        self.assertLess(writes[4].begin_ns, writes[4].end_ns)
        self.assertEqual(
            writes[4].begin_ns, cards["0"]["commands"][5][0])

    def test_incomplete_or_unknown_writes_fail(self):
        cards, expected = maps()
        writes = writes_for(4)
        cases = (
            ("missing_last", writes[:-1]),
            ("publications_only", writes[:4]),
            ("extra_write", writes + (writes[0],)),
            ("unknown_sequence", tuple(
                replace(write, sequence=None) if index == 0 else write
                for index, write in enumerate(writes))),
            ("unknown_begin", tuple(
                replace(write, begin_ns=None) if index == 0 else write
                for index, write in enumerate(writes))),
            ("unknown_end", tuple(
                replace(write, end_ns=None) if index == 0 else write
                for index, write in enumerate(writes))),
        )
        for name, bad in cases:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    summarize(
                        bad, cards, expected=expected,
                        clock_id=CLOCK, revoke_ns=60)

    def test_strict_fields_times_order_sequence_and_duty(self):
        cards, expected = maps()
        writes = writes_for(4)
        cases = (
            ("wrong_write_type", (object(),) + writes[1:]),
            ("wrong_container", None),
            ("rank_bool", (replace(writes[0], rank=True),) + writes[1:]),
            ("rank_range", (replace(writes[0], rank=4),) + writes[1:]),
            ("release_type", (replace(writes[0], release=0),) + writes[1:]),
            ("duty_bool", (replace(writes[0], duty=True),) + writes[1:]),
            ("begin_bool", (replace(writes[0], begin_ns=True),) + writes[1:]),
            ("begin_zero", (replace(writes[0], begin_ns=0),) + writes[1:]),
            ("time_reversed", (
                replace(writes[0], begin_ns=43, end_ns=42),) + writes[1:]),
            ("time_overlap", writes[:1] + (
                replace(writes[1], begin_ns=41, end_ns=43),
            ) + writes[2:]),
            ("rank_order", (writes[1], writes[0]) + writes[2:]),
            ("release_order", (
                writes[4], writes[0], writes[1], writes[2], writes[3],
            ) + writes[5:]),
            ("publication_release", (
                replace(writes[0], release=True),) + writes[1:]),
            ("hold_release", writes[:4] + (
                replace(writes[4], release=False),) + writes[5:]),
            ("hold_duty", writes[:4] + (
                replace(writes[4], duty=1),) + writes[5:]),
            ("three_active", writes[:2] + (
                replace(writes[2], duty=0),) + writes[3:]),
            ("no_active", tuple(
                replace(write, duty=0) if index < 4 else write
                for index, write in enumerate(writes))),
            ("sequence_gap", writes[:4] + (
                replace(writes[4], sequence=6),) + writes[5:]),
        )
        for name, bad in cases:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    summarize(
                        bad, cards, expected=expected,
                        clock_id=CLOCK, revoke_ns=60)

    def test_command_mismatch_fails_after_valid_yield(self):
        for name in ("card_begin", "card_hold_end",
                     "write_grant_begin", "write_hold_end"):
            with self.subTest(name=name):
                cards, expected = maps()
                writes = list(writes_for(2))
                if name == "card_begin":
                    cards["0"]["commands"][4] = (42, 43, 1)
                elif name == "card_hold_end":
                    cards["0"]["commands"][5] = (80, 82, 0)
                elif name == "write_grant_begin":
                    writes[0] = replace(
                        writes[0], begin_ns=40, end_ns=42)
                else:
                    writes[4] = replace(writes[4], end_ns=82)
                selected, reference = chosen(cards, expected, 2)
                yield446.summarize(
                    selected, expected=reference,
                    clock_id=CLOCK, revoke_ns=60)
                with self.assertRaises(ValueError):
                    summarize(
                        tuple(writes), cards, expected=expected,
                        clock_id=CLOCK, revoke_ns=60)

    def test_missing_selected_rank_fails(self):
        cards, expected = maps()
        writes = writes_for(2)
        bad_cards = {rank: card for rank, card in cards.items()
                     if rank != "1"}
        bad_expected = {
            rank: ref for rank, ref in expected.items() if rank != "0"}
        for name, card_map, expected_map in (
                ("card", bad_cards, expected),
                ("expected", cards, bad_expected)):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    summarize(
                        writes, card_map, expected=expected_map,
                        clock_id=CLOCK, revoke_ns=60)


if __name__ == "__main__":
    unittest.main()
