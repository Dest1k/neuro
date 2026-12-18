"""Synthetic VCR timing fields. No recorder or engine is invoked."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vcr_cadence import TapGroups, read_vcr_groups


class TapGroupsTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(output_tokens=9, ttft_ms=24.25, itl_ms=[0, 17.5],
                        itl_tokens=[5, 2], finish_reason="length")
        self.counts = dict(expected_tokens=9, expected_groups=3)

    def test_preserve_whole_bursts_and_zero_gap(self):
        groups = read_vcr_groups(self.row, **self.counts)
        self.assertEqual(groups, TapGroups(24.25, 2, ((0, 5), (17.5, 2))))
        self.assertFalse(hasattr(groups, "server_itl_ms"))

    def test_schema_default_applies_only_after_first_group(self):
        self.row.pop("itl_tokens")
        self.row["finish_reason"] = "stop"
        self.assertEqual(read_vcr_groups(self.row, **self.counts),
                         TapGroups(24.25, 7, ((0, 1), (17.5, 1))))

    def test_one_token_without_gaps(self):
        row = dict(finish_reason="stop", ttft_ms=2, output_tokens=1)
        self.assertEqual(read_vcr_groups(row, expected_groups=1, expected_tokens=1),
                         TapGroups(2, 1, ()))
        with self.assertRaises(ValueError):
            read_vcr_groups(dict(row, output_tokens=3), expected_groups=1, expected_tokens=3)

    def test_bad_rows(self):
        for patch in (dict(itl_ms=[17]), dict(itl_ms=None), dict(itl_summary={}),
                      dict(itl_tokens=[3]), dict(itl_tokens=[0, 2]), dict(itl_tokens=[8, 1]),
                      dict(itl_tokens=[True, 1]), dict(itl_tokens=None), dict(ttft_ms=True),
                      dict(ttft_ms=float("inf")), dict(itl_ms=[float("nan"), 1]),
                      dict(itl_ms=[1, -2]), dict(finish_reason="abort"),
                      dict(finish_reason="error"), dict(output_tokens=9.0)):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                read_vcr_groups({**self.row, **patch}, **self.counts)

    def test_missing_fields_or_disagreement(self):
        for field in ("ttft_ms", "finish_reason", "itl_ms", "output_tokens"):
            bad = self.row.copy()
            del bad[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_vcr_groups(bad, **self.counts)
        for total, groups in ((8, 3), (9, 2), (9, 4), (9, True), (9.0, 3)):
            with self.assertRaises(ValueError):
                read_vcr_groups(self.row, expected_groups=groups, expected_tokens=total)


if __name__ == "__main__":
    unittest.main()
