# SPDX-License-Identifier: MIT
from copy import deepcopy
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from journal_bins import journal_bins

SITES = ("claim", "reserve", "finish", "other")
KEYS = ("rewrite", "file_sync", "directory_sync")


def bins(rows):
    return {key: (len(rows), sum(values), max(values, default=0), 0)
            for i, key in enumerate(KEYS) for values in [[r[i] for r in rows]]}


class LedgerTime(unittest.TestCase):
    def test_partition(self):
        rand = random.Random(248)
        for _ in range(500):
            split, expected, rows = {}, {}, []
            for name in SITES:
                samples = [tuple(rand.randrange(100000) for _ in KEYS)
                           for _ in range(rand.randrange(12))]
                expected[name] = tuple(sum(r[i] for r in samples) for i in range(3))
                part = [(sum(row), *row[1:]) for row in samples]
                rows.extend(part)
                split[name] = bins(part)
            flat = bins(rows)
            saved = deepcopy((flat, split))
            self.assertEqual(journal_bins(flat, split), expected)
            self.assertEqual((flat, split), saved)

    def test_invalid(self):
        split = {name: bins([(9, 3, 5)]) for name in SITES}
        flat = bins([(9, 3, 5)] * 4)
        for counter in [(5, 36, 9, 0), (4, 35, 9, 0), (4, 36, 10, 0),
                        (4, 36, 9, 1), (0, 1, 0, 0), (True, 36, 9, 0),
                        (-1, 0, 0, 0), (4, 2**64, 2**63, 0), [4, 36, 9, 0]]:
            with self.assertRaises(ValueError):
                journal_bins(dict(flat, rewrite=counter), split)
        for wrong in [dict(split, unexpected={}), dict(split, claim=dict(split["claim"], x=0)),
                      dict(split, claim=bins([(7, 3, 5)]), finish=bins([(11, 3, 5)]))]:
            with self.assertRaises(ValueError):
                journal_bins(bins([(7, 3, 5), (11, 3, 5), (9, 3, 5), (9, 3, 5)]), wrong)

    def test_no_assumption_of_equal_call_counts(self):
        split = {name: bins([]) for name in SITES}
        split["other"] = dict(bins([(12, 4, 0)]), file_sync=(2, 4, 3, 0),
                              directory_sync=(0, 0, 0, 0))
        self.assertEqual(journal_bins(split["other"], split)["other"], (8, 4, 0))
