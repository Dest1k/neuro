# SPDX-License-Identifier: MIT
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from tools.experiments.gb202.decode359 import (
    fanout449,
    publish359,
    test_fanout449,
    test_publish359,
)

if __package__:
    from .startspan454 import summarize
else:
    from startspan454 import summarize


CLOCK = test_fanout449.CLOCK


class TestStartspan454(unittest.TestCase):
    def publisher_case(self, width, cancel=()):
        fixture = test_publish359
        generations = tuple(
            test_fanout449.generate(rank) for rank in range(4))
        now = fixture.NOW
        writers = tuple(fixture.Writer() for _ in range(4))
        pulse = publish359.Publisher(
            replace(fixture.PLAN, width=width),
            writers,
            generations,
            clock=lambda: now,
            armed=lambda operation, stop: True,
            close_all=lambda: None,
        )
        lines = tuple(
            f"NPREP1 2 {now - fixture.MS} {generation}\n".encode()
            for generation in generations
        )
        warm = tuple(
            (fixture.hold(2, 980, generation),)
            for generation in generations
        )
        proposal = pulse.publish(
            fixture.SAMPLE, lines[:width], warm[:width])
        self.assertEqual(
            proposal.duty, (1,) * width + (0,) * (4 - width))
        revoke = now + 50
        now = revoke + 10
        pulse.revoke()

        cards, expected = test_fanout449.maps()
        for rank in range(width):
            grant, hold = pulse.writes[rank], pulse.writes[4 + rank]
            commands = {
                2: (warm[rank][0].sent_ns,
                    warm[rank][0].sent_ns, 0),
            }
            commands[grant.sequence] = (
                grant.begin_ns, grant.end_ns, grant.duty)
            commands[hold.sequence] = (
                hold.begin_ns, hold.end_ns, hold.duty)
            seen = now + rank
            if rank in cancel:
                tail = (
                    f"NDRAIN2 4 {seen} 0 0 0 {seen + 2} 0 "
                    f"{generations[rank]}\n"
                ).encode()
            else:
                admit = grant.begin_ns + 9 + 2 * rank
                submit = grant.begin_ns + 14 + 2 * rank
                done = grant.begin_ns + 29 + 2 * rank
                tail = (
                    f"NRESUME1 3 {done} {admit} 0\n"
                    f"NDRAIN2 4 {seen} {admit} {submit} {done} "
                    f"{seen + 2} 61440 {generations[rank]}\n"
                ).encode()
            cards[str(rank)].update(
                commands=commands,
                output=warm[rank][0].ack + lines[rank] + tail,
            )
        return pulse.writes, cards, expected, revoke

    def test_real_publisher_widths_and_entry_spread(self):
        for width in (1, 2, 4):
            with self.subTest(width=width):
                writes, cards, expected, revoke = self.publisher_case(width)
                result = summarize(
                    writes,
                    cards,
                    expected=expected,
                    clock_id=CLOCK,
                    revoke_ns=revoke,
                )
                self.assertEqual(
                    result["ranks_with_work"],
                    [str(rank) for rank in range(width)],
                )
                for rank in range(width):
                    self.assertEqual(result["by_rank"][str(rank)], {
                        "grant_offset_ns": 0,
                        "admit_offset_ns": 9 + 2 * rank,
                        "completion_offset_ns": 29 + 2 * rank,
                    })
                self.assertEqual(
                    result["admit_spread_ns"], 2 * (width - 1))
                self.assertEqual(
                    result["last_completion_ns"], 29 + 2 * (width - 1))

    def test_real_publisher_partial_and_total_cancellation(self):
        for width in (1, 2, 4):
            with self.subTest(width=width):
                cancelled = width - 1
                writes, cards, expected, revoke = self.publisher_case(
                    width, cancel={cancelled})
                result = summarize(
                    writes,
                    cards,
                    expected=expected,
                    clock_id=CLOCK,
                    revoke_ns=revoke,
                )
                self.assertEqual(
                    result["ranks_with_work"],
                    [str(rank) for rank in range(width) if rank != cancelled],
                )
                self.assertIsNone(result["admit_spread_ns"])
                self.assertIsNone(result["last_completion_ns"])
                self.assertEqual(
                    result["by_rank"][str(cancelled)],
                    {
                        "grant_offset_ns": 0,
                        "admit_offset_ns": None,
                        "completion_offset_ns": None,
                    },
                )
                for rank in range(width):
                    if rank == cancelled:
                        continue
                    self.assertEqual(result["by_rank"][str(rank)], {
                        "grant_offset_ns": 0,
                        "admit_offset_ns": 9 + 2 * rank,
                        "completion_offset_ns": 29 + 2 * rank,
                    })

    def test_fanout_fixtures_keep_grant_offset_separate(self):
        for width in (1, 2, 4):
            with self.subTest(width=width):
                cards, expected = test_fanout449.maps()
                writes = test_fanout449.writes_for(width)
                result = summarize(
                    writes,
                    cards,
                    expected=expected,
                    clock_id=CLOCK,
                    revoke_ns=60,
                )
                base = fanout449.summarize(
                    writes,
                    cards,
                    expected=expected,
                    clock_id=CLOCK,
                    revoke_ns=60,
                )
                self.assertEqual(
                    result["ranks_with_work"], base["ranks_with_work"])
                for rank in range(width):
                    key = str(rank)
                    grant = 2 * rank
                    self.assertEqual(result["by_rank"][key], {
                        "grant_offset_ns": grant,
                        "admit_offset_ns": (
                            grant
                            + base["by_rank"][key]["grant_to_admit_ns"]),
                        "completion_offset_ns": (
                            grant
                            + base["by_rank"][key]["grant_to_completion_ns"]),
                    })
                self.assertEqual(
                    result["admit_spread_ns"], 2 * (width - 1))
                self.assertEqual(
                    result["last_completion_ns"], 29 + 2 * (width - 1))

    def test_last_admission_and_completion_can_differ(self):
        writes = test_fanout449.writes_for(4)
        cards, expected = test_fanout449.maps()
        # Grant starts are 41, 43, 45, 47. Rank 1 enters last,
        # rank 0 returns last. Rank 2 returned without completing a tile.
        for key, (admit, done, tiles) in enumerate((
                (49, 79, 61440), (58, 65, 61440), (48, 62, 0), (50, 67, 61440))):
            card = cards[str(key)]
            seen = 85 + 2 * key
            prefix, _, _ = card["output"].partition(b"NRESUME1")
            card["output"] = prefix + (
                f"NRESUME1 4 {done} {admit} 0\n"
                f"NDRAIN2 5 {seen} {admit} {admit + 1} {done} "
                f"{seen + 5} {tiles} {card['generation']}\n"
            ).encode()
        result = summarize(writes, cards, expected=expected,
                           clock_id=CLOCK, revoke_ns=60)
        self.assertEqual(result["ranks_with_work"], ["0", "1", "2", "3"])
        self.assertEqual(result["admit_spread_ns"], 10)
        self.assertEqual(result["last_completion_ns"], 38)
        self.assertEqual(result["by_rank"]["2"], dict(
            grant_offset_ns=4, admit_offset_ns=7, completion_offset_ns=21))

    def test_all_four_rank_cancellation_patterns(self):
        for mask in range(16):
            with self.subTest(mask=mask):
                cancelled = {i for i in range(4) if mask & (1 << i)}
                writes, cards, expected, revoke = self.publisher_case(4, cancelled)
                result = summarize(writes, cards, expected=expected,
                                   clock_id=CLOCK, revoke_ns=revoke)
                self.assertEqual(result["ranks_with_work"],
                                 [str(i) for i in range(4) if i not in cancelled])
                self.assertEqual(result["admit_spread_ns"], None if mask else 6)
                self.assertEqual(result["last_completion_ns"], None if mask else 35)
                for i in cancelled:
                    self.assertEqual(result["by_rank"][str(i)], dict(
                        grant_offset_ns=0, admit_offset_ns=None, completion_offset_ns=None))

    def test_bad_binding_is_refused(self):
        for name in ("uuid", "clock", "command", "missing"):
            with self.subTest(name=name):
                cards, expected = test_fanout449.maps()
                writes = test_fanout449.writes_for(2)
                if name == "uuid":
                    expected["0"]["uuid"] = test_fanout449.gpu_id(2)
                elif name == "clock":
                    cards["0"]["clock_id"] = "other"
                elif name == "command":
                    cards["0"]["commands"][4] = (42, 43, 1)
                else:
                    del cards["1"]
                with self.assertRaises(ValueError):
                    summarize(
                        writes,
                        cards,
                        expected=expected,
                        clock_id=CLOCK,
                        revoke_ns=60,
                    )

    def test_only_requested_offsets_are_returned(self):
        cards, expected = test_fanout449.maps()
        writes = test_fanout449.writes_for(2)
        result = summarize(
            writes,
            cards,
            expected=expected,
            clock_id=CLOCK,
            revoke_ns=60,
        )
        self.assertEqual(set(result), {
            "by_rank",
            "admit_spread_ns",
            "last_completion_ns",
            "ranks_with_work",
        })
        for row in result["by_rank"].values():
            self.assertEqual(set(row), {
                "grant_offset_ns",
                "admit_offset_ns",
                "completion_offset_ns",
            })
            for value in row.values():
                self.assertIs(type(value), int)
        self.assertIs(type(result["admit_spread_ns"]), int)
        self.assertIs(type(result["last_completion_ns"]), int)
        rendered = repr(result)
        for forbidden in (
                "GPU-", "uuid", "generation", "clock_id", "revoke",
                "begin_ns", "end_ns", "seen", "ack", "tiles",
                "outstanding", "overlap", "pool"):
            self.assertNotIn(forbidden, rendered)


if __name__ == "__main__":
    unittest.main()
