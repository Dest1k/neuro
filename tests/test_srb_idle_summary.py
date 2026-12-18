"""Synthetic fixtures only. Do not issue requests or connect to a pool."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from srb_idle_summary import summarize


def fixture():
    # Irregular 0.25, 0.75, 0.50 second gaps. Energy per card 12.5 + 150 + 125 J.
    mid = [1_000_000, 251_000_000, 1_001_000_000, 1_501_000_000]
    rows = [[t-100, t+100, 0, [[3500, 80, mw, 60, 0] for _ in range(4)]]
            for t, mw in zip(mid, (20000, 80000, 320000, 180000))]
    marks = [[t+200, 1, i*10] for i, t in enumerate(mid)]
    lo, hi = marks[1][0], marks[2][0]
    return dict(rows=rows, marks=marks, error=None,
                log=dict(span=1.5, warnings=[], diff=[1000], single=1000,
                         acks=[[lo, hi, 3, 1, 0, None], [lo, hi, 2, 0, 1, None]],
                         totals=[[lo, hi, 100.5]]))


class IdleSummary(unittest.TestCase):
    def test_denominators(self):
        r = summarize(fixture())
        self.assertEqual((r["accepted"], r["rejected"], r["stale_flags"]), (1, 1, 1))
        self.assertEqual(r["difficulty_per_second"], 1000/1.5)
        self.assertEqual(r["cards"][3]["accepted"], 1)
        self.assertEqual(r["reported_total_th_s"], [100.5])
        self.assertAlmostEqual(r["board_wh"]*3600, 1150)
        self.assertEqual(r["common_seconds"], 1.25)
        self.assertEqual(r["common_board_j"], 1100)
        self.assertAlmostEqual(r["difficulty_per_board_j"], 1000/1100)
        self.assertFalse(r["independent_pool_accounting"])

    def test_no_invented_ack_timestamp(self):
        for i in (0, 2):
            data = fixture()
            data["log"]["acks"][0][:2] = [mark[0] for mark in data["marks"][i:i+2]]
            r = summarize(data)
            self.assertEqual(r["accepted"], 1)
            self.assertIsNone(r["difficulty_per_board_j"])

    def test_no_shared_duration(self):
        data = fixture()
        data["marks"] = data["marks"][:2]
        data["rows"] = data["rows"][:2]
        data["log"]["span"] = 0.25
        with self.assertRaisesRegex(ValueError, "no common"):
            summarize(data)

    def test_invalid_export(self):
        for path, replacement in (
            (("error",), "bad"), (("log", "diff"), [1000, 2000]), (("log", "single"), None),
            (("log", "warnings"), ["ledger"]), (("marks", 1, 1), 2), (("marks", 2, 2), 0),
            (("log", "acks", 0, 1), 1), (("log", "acks", 0, 2), 4), (("log", "span"), 1.6),
            (("rows", 0, 2), 1), (("rows", 1, 3, 0, 1), 92), (("rows", 0, 3, 1, 4), 32),
            (("rows", 0, 3, 0, 0), 511), (("rows", 0, 3, 0, 2), 0),
        ):
            data = fixture()
            obj = data
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = replacement
            with self.subTest(path=path), self.assertRaises(ValueError):
                summarize(data)

    def test_gap(self):
        data = fixture()
        for row, mark in zip(data["rows"][2:], data["marks"][2:]):
            row[0] += 500_000_000
            row[1] += 500_000_000
            mark[0] += 500_000_000
        with self.assertRaisesRegex(ValueError, "gap"):
            summarize(data)


if __name__ == "__main__":
    unittest.main()
