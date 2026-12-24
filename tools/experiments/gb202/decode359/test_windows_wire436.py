# SPDX-License-Identifier: MIT
"""Disjoint decode windows with the single-generation wire reader and synthetic frames."""
from fractions import Fraction
import unittest

if __package__:
    from .test_overlap359 import CLOCK, GRID, card, summarize
    from .windows436 import combine
else:
    from test_overlap359 import CLOCK, GRID, card, summarize
    from windows436 import combine


class WindowsWire436(unittest.TestCase):
    def test_calendar_once(self):
        rows = {str(i): card(i) for i in range(4)}
        for row in rows.values():
            row["commands"].update({4: (280, 281, 0), 5: (296, 297, 1), 6: (340, 341, 0)})
            g = row["generation"]
            row["output"] += (f"NDRAIN2 4 282 130 131 140 283 {GRID} {g}\n"
                              "NRESUME1 5 320 301 140\n"
                              f"NDRAIN2 6 342 301 305 320 343 {2*GRID} {g}\n").encode()
            row["classified_tiles"] = 2 * GRID
        args = dict(elapsed_ns=(10, 410), clock_id=CLOCK, tiles_per_attempt=GRID, summarize=summarize)
        measured = combine(rows, intervals=((100, 240), (300, 330)), **args)
        hashes = 8 * GRID * 524288
        self.assertEqual(measured["decode_ns"], 170)
        self.assertEqual(measured["elapsed_ns"], 400)
        self.assertEqual(measured["classified_tiles"], 8 * GRID)
        self.assertEqual(measured["decode_tiles_lower"], 8 * GRID)
        self.assertEqual(measured["decode_th_s_lower"], Fraction(hashes, 170_000))
        self.assertEqual(measured["elapsed_th_s"], Fraction(hashes, 400_000))
        self.assertIsNone(measured["pool_accepted_work"])
        self.assertIsNone(measured["kernel_overlap_ns"])
        # Exact right edge excludes the final completion.
        partial = combine(rows, intervals=((100, 240), (300, 320)), **args)
        self.assertIsNone(partial["decode_th_s_lower"])
        self.assertEqual(partial["elapsed_th_s"], measured["elapsed_th_s"])
