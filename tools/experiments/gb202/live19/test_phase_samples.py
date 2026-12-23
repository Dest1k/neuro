"""Deterministic CPU samples in the client clock domain."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase_samples import summarize


class Alignment(unittest.TestCase):
    def setUp(self):
        self.report = dict(content_first_ns=101_000, content_last_ns=125_000)
        self.phase = dict(mono_ns=500_000, boot_ns=100_000, uncertainty_ns=1000,
                          rows=[[0, 3, 3000, 600000, 88, 100],
                                [1, 5, 800, 200000, 60, 33],
                                [21, 24, 900, 220000, 61, 43],
                                [23, 25, 3000, 600000, 88, 100]])

    def test_only_whole_samples(self):
        result = summarize(self.phase, self.report)
        self.assertEqual(result["samples"], 2)
        self.assertEqual(result["sm_mhz"], dict(min=800, median=850, max=900))
        self.assertEqual(result["power_mw"]["median"], 210000)
        self.assertEqual(result["util_pct"]["median"], 38)
        self.assertEqual(result["temp_c"]["median"], 60.5)

    def test_optional_telemetry(self):
        for v in (None, {}, dict(self.phase, uncertainty_ns=1_000_001),
                  dict(self.phase, rows=self.phase["rows"] * 33),
                  dict(self.phase, rows=self.phase["rows"][::-1]),
                  dict(self.phase, rows=[[1, 2, 800, True, 60, 33]])):
            self.assertIsNone(summarize(v, self.report))

    def test_missing_interval_or_no_full_sample(self):
        for end in (101_000, 102_000, 105_999):
            self.assertIsNone(summarize(self.phase, dict(self.report, content_last_ns=end)))
        self.assertIsNone(summarize(self.phase, {}))


if __name__ == "__main__":
    unittest.main()
