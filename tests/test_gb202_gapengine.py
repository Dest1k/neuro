"""Mutate copies of the published CPU tapes. Never run the original experiment."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.gapengine import TTL, parse, read_records, replay


class TestGapEngine(unittest.TestCase):
    def setUp(self):
        self.records = read_records()
        self.name = "0-base.txt"
        self.lines = self.records[self.name].splitlines()

    def edit(self, prefix, field, value):
        index = next(i for i, line in enumerate(self.lines) if line.startswith(prefix))
        parts = self.lines[index].split()
        parts[field] = value
        self.lines[index] = b" ".join(parts)
        self.records[self.name] = b"\n".join(self.lines) + b"\n"

    def test_paired_results(self):
        result = replay(self.records)
        self.assertEqual(result["pairs"], 20)
        stats = result["median_ns"]
        self.assertEqual(stats["entry"]["strict_wins"], 20)
        self.assertEqual(stats["entry"]["gain"], 1_520_250.5)
        self.assertEqual(stats["ack_entry"]["wins"], 19)
        self.assertEqual(stats["ack_entry"]["worst_gain"], -176_899)
        self.assertEqual(stats["done"]["gain"], 1_501_701.5)
        self.assertEqual(result["cold_ns"]["base"][0]["prepare"], 85_337_800)

    def test_panel_substitution(self):
        self.edit(b"panel 6 ", -1, b"0" * 64)
        with self.assertRaisesRegex(ValueError, "panel mismatch"):
            replay(self.records)

    def test_missing_ack(self):
        self.records[self.name] = (
            b"\n".join(row for row in self.lines if not row.startswith(b"NDRAIN2 13 "))
            + b"\n"
        )
        with self.assertRaisesRegex(ValueError, "NDRAIN2"):
            replay(self.records)

    def test_wrong_tiles(self):
        self.edit(b"NDRAIN2 13 ", -2, b"61440")
        with self.assertRaisesRegex(ValueError, "HOLD identity"):
            replay(self.records)

    def test_previous_done(self):
        self.edit(b"NRESUME1 12 ", -1, b"0")
        with self.assertRaisesRegex(ValueError, "resume chain"):
            replay(self.records)

    def test_hold_expired_at_ttl(self):
        start = int(
            next(row.split()[1] for row in self.lines if row.startswith(b"write "))
        )
        self.edit(b"NDRAIN2 1 ", -3, str(start + TTL).encode())
        with self.assertRaisesRegex(ValueError, "HOLD timing"):
            replay(self.records)

    def test_zero_stamp(self):
        self.edit(b"write ", 4, b"0")
        with self.assertRaisesRegex(ValueError, "NIF1 clock"):
            replay(self.records)

    def test_zero_or_pre_read_deadline(self):
        ready = int(
            next(row.split()[4] for row in self.lines if row.startswith(b"marks "))
        )
        for deadline in (0, ready + 3_000_000):
            with self.subTest(deadline=deadline):
                self.edit(b"marks ", 9, str(deadline).encode())
                with self.assertRaisesRegex(ValueError, "final read deadline"):
                    replay(self.records)

    def test_checkpoint_roles(self):
        self.edit(b"reopen ", 2, b"0")
        with self.assertRaisesRegex(ValueError, "final state"):
            replay(self.records)

    def test_repeat_generation(self):
        first = self.lines[0].split()[2]
        other = self.records["1-wake.txt"]
        second = other.splitlines()[0].split()[2]
        self.records["1-wake.txt"] = other.replace(second, first)
        with self.assertRaisesRegex(ValueError, "duplicate generation"):
            replay(self.records)

    def test_reader_can_beat_writer_return(self):
        granted = int(
            next(row.split()[2] for row in self.lines if row.startswith(b"marks "))
        )
        writes = [row for row in self.lines if row.startswith(b"write ")]
        self.edit(writes[1], 2, str(granted + 1).encode())
        _, rows = parse(self.records[self.name], 0)
        self.assertEqual(rows[0]["wait"], 0)
        self.assertGreater(rows[0]["wait_hi"], 0)


if __name__ == "__main__":
    unittest.main()
