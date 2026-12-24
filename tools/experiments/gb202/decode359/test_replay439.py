# SPDX-License-Identifier: MIT
import unittest
from fractions import Fraction
from unittest import mock

if not __package__:
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from tools.experiments.gb202.decode359 import overlap359, windows436
from tools.experiments.gb202.decode359.replay439 import combine
from tools.experiments.gb202.decode359.test_overlap359 import (
    CLOCK as WIRE_CLOCK, GRID as WIRE_GRID, card,
)


CLOCK = "boot"
GRID = 8
ELAPSED = (0, 500)
WINDOWS = ((100, 240), (300, 330))

EVENTS = {
    1: (0, 0, 0, 0, 60),
    2: (180, 150, 0),
    3: (0, 160, 0, 200, 300),
}
COUNTS = {1: GRID, 2: GRID, 3: 4 * GRID}
OUTPUT = (
    "NPROG1 40 0 0\n"
    "NDRAIN2 1\n"
    "NRESUME1 2\n"
    f"NPROG1 120 {2 * GRID} 0\n"
    "NDRAIN2 3\n"
    f"NPROG1 350 {4 * GRID} 0\n"
    f"NPROG1 450 {5 * GRID} 0\n"
).encode()
COMMANDS = {
    1: (0, 10, 0),
    2: (20, 30, 0),
    3: (40, 50, 0),
}


def make_card(index, *, generation=None, uuid=None):
    return {
        "clock_id": CLOCK,
        "uuid": uuid if uuid is not None else
        f"GPU-00000000-0000-0000-0000-{index + 1:012x}",
        "generation": generation if generation is not None
        else f"g{index}",
        "output": OUTPUT,
        "commands": dict(COMMANDS),
        "classified_tiles": 10 * GRID,
    }


def fake_record_bytes(events=None, counts=None):
    calls = []
    events = EVENTS if events is None else events
    counts = COUNTS if counts is None else counts

    def fake(output, commands, *, generation, shutdown_ns):
        calls.append(generation)
        return dict(events), dict(counts)

    return fake, calls


class TestReplay439(unittest.TestCase):
    def reference(self, cards, intervals=WINDOWS):
        return windows436.combine(
            cards,
            intervals=intervals,
            elapsed_ns=ELAPSED,
            clock_id=CLOCK,
            tiles_per_attempt=GRID,
            summarize=overlap359.summarize,
        )

    def replay(self, cards, intervals=WINDOWS):
        return combine(
            cards,
            intervals=intervals,
            elapsed_ns=ELAPSED,
            clock_id=CLOCK,
            tiles_per_attempt=GRID,
        )

    def test_reference_equality_and_one_parse_per_card(self):
        hashes = overlap359._HASHES_PER_TILE
        for size in (1, 2, 4):
            with self.subTest(size=size):
                cards = {
                    str(i): make_card(i) for i in range(size)
                }
                fake, calls = fake_record_bytes()
                with mock.patch.object(
                        overlap359, "_record_bytes", side_effect=fake):
                    expected = self.reference(cards)
                    reference_calls = len(calls)
                    calls.clear()
                    measured = self.replay(cards)
                    optimized_calls = len(calls)
                    calls.clear()
                    again = self.replay(cards)
                    repeated_calls = len(calls)

                self.assertEqual(measured, expected)
                self.assertEqual(again, expected)
                self.assertEqual(reference_calls, size * len(WINDOWS))
                self.assertEqual(optimized_calls, size)
                self.assertEqual(repeated_calls, size)

                self.assertEqual(measured["decode_ns"], 170)
                self.assertEqual(measured["elapsed_ns"], 500)
                self.assertEqual(measured["classified_tiles"],
                                 size * 10 * GRID)
                self.assertEqual(measured["decode_tiles_lower"],
                                 size * 3 * GRID)
                self.assertEqual(
                    measured["decode_th_s_lower"],
                    Fraction(size * 3 * GRID * hashes, 170 * 1000),
                )
                self.assertEqual(
                    measured["elapsed_th_s"],
                    Fraction(size * 10 * GRID * hashes, 500 * 1000),
                )
                self.assertIs(measured["work_on_each_gpu"], True)
                self.assertIsNone(measured["pool_accepted_work"])
                self.assertIsNone(measured["kernel_overlap_ns"])
                for row in measured["by_rank"].values():
                    self.assertEqual(row["decode_tiles_lower"], 3 * GRID)
                    self.assertEqual(
                        row["decode_th_s_lower"],
                        Fraction(3 * GRID * hashes, 170 * 1000),
                    )

    def test_wire_intervals(self):
        rows = {str(i): card(i, 5) for i in range(4)}
        for row in rows.values():
            progress = b"".join(
                f"NPROG1 {t} {(t - 140) // 15 * WIRE_GRID} 10\n".encode()
                for t in range(145, 216, 5)
            )
            row["output"] = row["output"].replace(b"NDRAIN2 3", progress + b"NDRAIN2 3")
        for intervals in (((100, 220), (220, 320)), ((100, 221), (240, 260)),
                          ((120, 144), (145, 200), (200, 201), (250, 300))):
            kwargs = dict(intervals=intervals, elapsed_ns=(10, 410),
                          clock_id=WIRE_CLOCK, tiles_per_attempt=WIRE_GRID)
            expected = windows436.combine(rows, summarize=overlap359.summarize, **kwargs)
            with mock.patch.object(overlap359, "_record_bytes",
                                   wraps=overlap359._record_bytes) as parse:
                self.assertEqual(combine(rows, **kwargs), expected)
                self.assertEqual(parse.call_count, 4)
        rows["1"]["output"] = rows["1"]["output"].replace(b"220 270", b"220 411")
        with self.assertRaises(ValueError):
            combine(rows, **kwargs)

    def test_none_is_not_zero(self):
        cards = {"0": make_card(0)}
        fake, _ = fake_record_bytes()
        with mock.patch.object(
                overlap359, "_record_bytes", side_effect=fake):
            zero_expected = self.reference(cards, ((300, 330),))
            zero = self.replay(cards, ((300, 330),))
            none_expected = self.reference(cards, ((300, 360),))
            none = self.replay(cards, ((300, 360),))

        self.assertEqual(zero, zero_expected)
        self.assertEqual(none, none_expected)
        self.assertEqual(zero["decode_ns"], 30)
        self.assertEqual(zero["decode_tiles_lower"], 0)
        self.assertIsNotNone(zero["decode_tiles_lower"])
        self.assertEqual(zero["decode_th_s_lower"], Fraction(0, 1))
        self.assertIsNotNone(zero["decode_th_s_lower"])
        self.assertIs(zero["work_on_each_gpu"], False)
        self.assertEqual(none["decode_ns"], 60)
        self.assertIsNone(none["decode_tiles_lower"])
        self.assertIsNone(none["decode_th_s_lower"])
        self.assertEqual(none["elapsed_th_s"], zero["elapsed_th_s"])

    def test_sequence_generation_and_bound_checks_remain(self):
        def reject(cards, events=None):
            fake, _ = fake_record_bytes(events=events)
            with mock.patch.object(
                    overlap359, "_record_bytes", side_effect=fake):
                with self.assertRaises(ValueError):
                    self.reference(cards)
                with self.assertRaises(ValueError):
                    self.replay(cards)

        duplicate_generation = {
            str(i): make_card(i, generation="same")
            for i in range(2)
        }
        reject(duplicate_generation)

        duplicate_uuid = {
            str(i): make_card(i, uuid=make_card(0)["uuid"])
            for i in range(2)
        }
        reject(duplicate_uuid)

        bad_sequence = {"0": make_card(0)}
        bad_sequence["0"]["commands"] = {
            1: (0, 10, 0), 3: (20, 30, 0),
        }
        reject(bad_sequence)

        bad_command_bound = {"0": make_card(0)}
        bad_command_bound["0"]["commands"] = {
            1: (0, 10, 0), 2: (20, 30, 0), 3: (40, 600, 0),
        }
        reject(bad_command_bound)

        bad_events = dict(EVENTS)
        bad_events[2] = (600, 150, 0)
        reject({"0": make_card(0)}, events=bad_events)


if __name__ == "__main__":
    unittest.main()
