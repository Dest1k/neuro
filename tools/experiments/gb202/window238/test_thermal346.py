# SPDX-License-Identifier: MIT
"""Counterfactual exclusions and timing bounds on archived observations."""
from collections import Counter
import csv
import os
from pathlib import Path
from statistics import median
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import thermal346 as t

DATA = Path(__file__).with_name("thermal346-relative.csv")
ARCHIVE = os.environ.get("WINDOW238_THERMAL346")


class Thermal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with DATA.open(newline="") as stream:
            cls.rows = list(csv.DictReader(stream))
        cls.smi = [r for r in cls.rows if r["mode"] == "smi4"]
        cls.timed = [r for r in cls.smi if r["stock_lower_ns"]]
        cls.good = [r for r in cls.rows if r["outcome"] == "ok" and r["phase_peak_c"] and r["peaks"]]

    def test_cohorts(self):
        self.assertEqual(len(set(r["case"] for r in self.rows)), len(self.rows))
        self.assertEqual((len(self.rows), sum(bool(r["peaks"]) for r in self.rows),
                          sum(bool(r["phase_peak_c"]) for r in self.rows)), (124, 105, 91))
        self.assertEqual(Counter(r["mode"] for r in self.good), dict(single=41, nvml=22, smi4=19))
        self.assertEqual(Counter(r["requests"] for r in self.good), {"0": 12, "1": 16, "2": 54})
        self.assertEqual({r["case"]: r["fault_c"] for r in self.rows if r["outcome"] == "thermal"},
                         {"A32": "", "A54": "91"})

    def test_margin_and_trend(self):
        for mode, counts, combined in ((None, [18, 42, 42], None), ("single", [12, 24, 24], None),
                                       ("nvml", [3, 7, 7], [12, 16, 16]), ("smi4", [3, 11, 11], [7, 15, 15])):
            self.assertEqual(list(map(len, t.losses(self.rows, mode))), counts)
            if combined:
                self.assertEqual(list(map(len, t.losses(self.rows, mode, True))), combined)
            else:
                with self.assertRaises(ValueError):
                    t.losses(self.rows, mode, True)
        self.assertEqual(t.losses(self.smi)[0], ["B55", "A47", "A52"])
        self.assertEqual(t.losses(self.smi)[1], t.losses(self.smi)[2])
        self.assertEqual(sum(int(r["peaks"].split()[-1]) > int(r["peaks"].split()[0])
                             for r in self.good if r["mode"] == "smi4"), 5)

    def test_pair_exclusions(self):
        self.assertEqual(sum(bool(r["pair_first"]) for r in self.rows), 7)
        lost = t.pair_losses(self.rows)
        self.assertEqual(lost[0], [("A47", "B58"), ("A52", "B63")])
        self.assertEqual(list(map(len, lost)), [2, 7, 7])
        self.assertEqual(list(map(len, t.pair_losses(self.rows, True))), [4, 7, 7])
        with self.assertRaises(ValueError):
            t.pair_losses([r for r in self.rows if r["case"] != "B53"])

    def test_ages(self):
        self.assertEqual((len(self.smi), len(self.timed)), (26, 23))
        self.assertEqual({r["case"] for r in self.smi if r not in self.timed}, {"B60", "B61", "A51"})
        for tighten, high in ((False, 33_155_393_045), (True, 31_055_393_045)):
            intervals = [t.ages(r, tighten) for r in self.timed]
            self.assertEqual(list(map(median, zip(*intervals))), [28_427_282_168, high])
        self.assertEqual([median(int(r[k]) for r in self.timed) for k in ("stock_lower_ns", "stock_upper_ns")],
                         [16_401_264_379, 16_918_038_310])
        self.assertEqual([median(-int(r[k]) for r in self.timed) for k in ("prior_last_ns", "prior_first_ns")],
                         [10_894_604_366, 14_839_420_698])

    def test_abort(self):
        case, = (r for r in self.timed if r["case"] == "A54")
        self.assertEqual(t.ages(case, True), (25_431_309_284, 27_488_655_249))
        self.assertEqual((case["peaks"], case["phase_peak_c"], case["fault_c"]), ("87 87 87 88", "", "91"))
        self.assertEqual([88 > 90-m for m in (1, 2, 3)], [False, False, True])
        with self.assertRaises(ValueError):
            t.ages(case | dict(prior_last_ns=1))

    def test_first_sample_excludes_library_setup(self):
        costs = [int(r["first_nvml_ns"]) for r in self.rows if r["mode"] == "nvml"]
        self.assertEqual((len(costs), min(costs), median(costs), max(costs)),
                         (28, 27_074_767, 32_437_330.5, 48_134_210))

    @unittest.skipUnless(ARCHIVE, "closed local inputs required for extraction")
    def test_private_projection(self):
        self.assertEqual(t.table(list(t.extract(Path(ARCHIVE)))), DATA.read_text())


if __name__ == "__main__":
    unittest.main()
