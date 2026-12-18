"""Check the archived CPU observations and reject corrupted copies in memory."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.gapfast import TTL, read_records, replay


class TestGapFast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = read_records()

    def test_summary(self):
        report = replay(self.records)
        for tag, row in report.items():
            stock = tag.startswith("stock")
            self.assertEqual((row["calls"], row["measured"]), (24, 18))
            self.assertEqual(
                (row["extra"], row["measured_extra"]), (24, 18) if stock else (0, 0)
            )
            self.assertEqual(row["series_next"], 38 if stock else 36)
            self.assertEqual(row["steady_intervals"], 32)
        self.assertEqual(report["stock-OFF"]["median_ns"]["hold"], 102_850)
        self.assertEqual(report["candidate-OFF"]["median_ns"]["hold"], 60_800)
        self.assertEqual(report["stock-ON"]["steady_ns"]["spacing"], 96_749.5)
        self.assertEqual(report["candidate-ON"]["steady_ns"]["spacing"], 110_749.5)

    def corrupt(self, prefix, field, value, reason, name="stock/0-OFF.txt", offset=0):
        lines = self.records[name].splitlines()
        i = next(i for i, line in enumerate(lines) if line.startswith(prefix)) + offset
        words = lines[i].split()
        self.assertNotEqual(words[field], str(value).encode())
        words[field] = str(value).encode()
        lines[i] = b" ".join(words)
        with self.assertRaisesRegex(ValueError, reason):
            replay({**self.records, name: b"\n".join(lines) + b"\n"})

    def test_command_expiry(self):
        lines = self.records["stock/0-OFF.txt"].splitlines()
        first, grant = [int(x.split()[1]) for x in lines if x.startswith(b"write ")][:2]
        self.corrupt(b"NDRAIN2 1 ", 6, first + TTL, "HOLD timing")
        self.corrupt(b"NRESUME1 2 ", 3, grant + TTL, "grant TTL")

    def test_entry_before_next_grant(self):
        lines = self.records["stock/0-OFF.txt"].splitlines()
        ack = int(next(x.split()[6] for x in lines if x.startswith(b"NDRAIN2 12 ")))
        for t in (ack - 1, ack + 1):
            with self.subTest(t=t):
                self.corrupt(b"entry 4 ", 3, t, "entry during HOLD")

    def test_profile_and_chain(self):
        self.corrupt(b"NDRAIN2 12 ", 5, 4, "early cancellation", offset=1)
        self.corrupt(b"NDRAIN2 12 ", 3, -1, "unsigned field", offset=1)
        self.corrupt(b"NDRAIN2 12 ", 7, 0, "HOLD profile")
        self.corrupt(b"NDRAIN2 12 ", 8, "f" * 32, "generation")
        self.corrupt(b"NRESUME1 14 ", 4, 0, "resume")
        self.corrupt(b"entry 3 ", 4, 7, "entry index")
        self.corrupt(b"restart ", 2, 23, "restart")

    def test_series(self):
        name = "series/candidate-ON.txt"
        self.corrupt(b"call 5 ", 8, 0, "call timing", name)
        self.corrupt(b"call 19 ", 3, 18, "call index", name)
        self.corrupt(b"write ", 4, 0, "write clock", name)
        self.corrupt(b"restart ", 3, 1, "series restart", name)


if __name__ == "__main__":
    unittest.main()
