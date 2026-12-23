# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired import paired


def runs():
    for idx, mode in enumerate("ABBA" * 4):
        # The second run of each pair costs another 2 us per attempt.
        yield [str(idx // 2), mode, (20 + idx % 2 * 2 - (mode == "B")) * 2048000,
               32, 5000000, 32, 2000000]


class Paired(unittest.TestCase):
    def test_order_effect(self):
        r = paired(runs())["total"]
        self.assertEqual((r["delta_ab_us"], r["delta_ba_us"]), (1, -3))
        self.assertEqual(r["median_delta_us"], -1)
        self.assertEqual(r["faster_pairs"], 4)

    def test_bad_rows(self):
        with self.assertRaises(ValueError):
            paired(list(runs())[:-1])
        for column, value in [(0, "2"), (1, "B"), (2, 100), (3, 31), (4, 0), (5, 33)]:
            data = list(runs())
            data[0][column] = value
            with self.assertRaises(ValueError):
                paired(data)


if __name__ == "__main__":
    unittest.main()
