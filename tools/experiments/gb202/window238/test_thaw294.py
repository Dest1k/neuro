# SPDX-License-Identifier: MIT
"""Observe stock freeze state without reconstructing the spans between samples."""
import json
from pathlib import Path
import unittest

if __package__:
    from .thaw294 import thaw
else:
    from thaw294 import thaw


class Samples(unittest.TestCase):
    def test_idle_boundaries_and_active_sightings(self):
        rows = [(0, 0, 0, 0), (1, 0, 0, 1), (2, 0, 1, 0), (3, 0, 0, 1),
                (4, 1, 0, 0), (5, 1, 1, 0), (6, 0, 0, 1)]
        self.assertEqual(thaw(rows), (((0, 1, 0), (3, 3, None), (6, 6, None)), (4, 5)))
        self.assertEqual(thaw([(2**63-1, 1, 1, 1)]), ((), ()))

    def test_invalid_sample(self):
        row = (1, 0, 0, 1)
        for data in ([], (row,), [list(row)], [row[:-1]], [row, row], [row, (0, 0, 0, 0)],
                     [(1, 1, 1, 2)], [(1, False, 0, 1)], [(1, 0, 0.0, 1)], [(1, 0, -1, 0)],
                     [(2**63, 0, 0, 1)]):
            with self.assertRaises(ValueError) as err:
                thaw(data)
            self.assertFalse(err.exception.args)

    def test_b57(self):
        saved = json.loads(Path(__file__).with_name("thaw294-relative.json").read_bytes())
        dispose, verify = (list(map(tuple, saved[name])) for name in ("dispose", "verify"))
        self.assertEqual(thaw(dispose), (((0, 7, 5),), ()))
        self.assertEqual(thaw(verify), (((4, 10, None), (23, 34, 32)), (14, 15, 16, 17, 18, 19)))
        self.assertEqual(dispose[5][0]-dispose[0][0], 2592512108)
        self.assertEqual(verify[32][0]-verify[23][0], 4826488985)
        for rows in (dispose, verify):
            self.assertTrue(all(row[1:] == (0, 0, 0) for row in rows[-3:]))
