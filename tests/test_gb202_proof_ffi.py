"""CPU-only interval and provenance checks for the compact proof timing fixture."""

import json
import sys
import unittest
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import proof_ffi as ffi


class ProofFfiTests(unittest.TestCase):
    def test_exact_boundaries(self):
        # Distinct widths catch a swapped label, including across build/verify.
        points = [0]
        for width in range(1, 21):
            points.append(points[-1] + width)
        call = [points[13], points[20] - points[13], *points[1:13], *points[14:20]]
        row = ffi.split(call)
        self.assertEqual([row[k] for k in ffi.STAGES], list(range(1, 21)))
        self.assertEqual((row["ffi_build"], row["ffi_verify"]), (8, 19))
        self.assertEqual(row["signals"], 2 + 3 + 4)
        self.assertEqual(row["preflights"], 11 + 12 + 16 + 17)
        self.assertEqual(row["result"], 9 + 10 + 11 + 12 + 13)
        self.assertEqual(row["cpp"] + row["ffi"], row["total"])

    def test_broken_boundaries(self):
        times = [13, 7, *range(1, 13), *range(14, 20)]
        for index, value in (
            (0, 11),
            (1, 5),
            (2, -1),
            (7, 8),
            (8, 8),
            (19, 21),
            (5, True),
        ):
            bad = times.copy()
            bad[index] = value
            with self.assertRaises(ValueError):
                ffi.split(bad)
        with self.assertRaises(ValueError):
            ffi.split(times[:-1])

    def test_incomplete_pairs(self):
        rows = [json.loads(line) for line in ffi.DATA.read_bytes().splitlines()]
        for invalid in (rows[:-1], rows[::-1], rows + [rows[0]]):
            with self.assertRaises(ValueError):
                ffi.summarize(invalid)
        rows[1]["cal_ns"].pop()
        with self.assertRaises(ValueError):
            ffi.summarize(rows)

    def test_reject_foreign_output(self):
        with self.assertRaises(ValueError):
            ffi.decode(1, "B", b"unknown", b"", 0, 100)

    def test_measured_data(self):
        report = ffi.replay()
        self.assertEqual(report["first"]["probe_ns"]["total"]["n"], 8)
        warm = report["warm"]
        self.assertEqual(warm["probe_ns"]["total"]["n"], 312)
        self.assertEqual(warm["probe_ns"]["total"]["p50"], 7133370)
        self.assertEqual(warm["control_ns"]["total"]["min"], 5473115)
        self.assertAlmostEqual(warm["share_pct"]["ffi_of_total"], 59.825576, places=5)
        self.assertAlmostEqual(
            warm["share_pct"]["signals_of_build"], 49.459191, places=5
        )
        self.assertEqual(warm["both_within_5ms_but_sum_over"], 170)
        self.assertEqual(warm["over_5_ms"]["total"], 312)
        slow = warm["ffi_verify_in_slow_verify_ns"]
        self.assertEqual((len(slow), min(slow), max(slow)), (5, 5090114, 8659424))
        deltas = warm["paired_median_delta_ns"]["total"]
        self.assertEqual((median(deltas), sum(t > 0 for t in deltas)), (-167000, 4))
        self.assertEqual(report["calibration_ns"]["n"], 5752)
        self.assertEqual(report["calibration_ns"]["p50"], 4400)


if __name__ == "__main__":
    unittest.main()
