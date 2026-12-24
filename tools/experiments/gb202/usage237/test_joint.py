# SPDX-License-Identifier: MIT
from itertools import combinations_with_replacement
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import joint
from joint_pair import _clock, _summary, compare
from silence import silence


def _ticks(a, b, threshold):
    """Independent reference, one unit of duration per tick."""
    lo, hi = max(a[0], b[0]), min(a[-1], b[-1])
    if hi <= lo:
        return None

    def quiet(updates):
        return {t for t in range(lo, hi)
                if t - max(stamp for stamp in updates if stamp <= t) >= threshold}

    x, y = quiet(a), quiet(b)
    return dict(overlap_ns=hi-lo, a_ns=len(x), b_ns=len(y),
                both_ns=len(x & y), either_ns=len(x | y))


class Joint(unittest.TestCase):
    def test_all_short_sequences(self):
        streams = [list(s) for n in (2, 3, 4)
                   for s in combinations_with_replacement(range(4), n)]
        for a in streams:
            for b in streams:
                for threshold in range(4):
                    self.assertEqual(joint(a, b, threshold), _ticks(a, b, threshold))

    def test_threshold_precedes_overlap(self):
        # A has already been quiet for eight units at B's first update.
        self.assertEqual(joint([0, 12], [8, 18], 4),
                         dict(overlap_ns=4, a_ns=4, b_ns=0, both_ns=0, either_ns=4))
        self.assertIsNone(joint([1, 2], [2, 3], 0))
        self.assertIsNone(joint([5, 5], [2, 8], 1))

    def test_multiple_intersections_with_shared_end(self):
        a = [0, 5, 19, 20, 32, 54]
        b = [2, 13, 16, 20, 42, 54]
        for threshold in (0, 1, 3, 7, 42):
            reference = _ticks(a, b, threshold)
            for offset in (0, 10**18):
                self.assertEqual(joint([t + offset for t in a], [t + offset for t in b],
                                       threshold), reference)

    def test_invalid(self):
        for bad in (None, (), [], [1], [1, 0], [-1, 1], [0, False], [1, 1.0]):
            with self.assertRaises(ValueError):
                joint(bad, [1, 3], 2)
            with self.assertRaises(ValueError):
                joint([1, 3], bad, 2)
        for threshold in (None, -1, True, 2.0):
            with self.assertRaises(ValueError):
                joint([1, 3], [1, 3], threshold)

    def test_long_pause_outside_joint_phase(self):
        ms = 1_000_000
        rows = [dict(chunk_ns=[ms * t for t in times], body_ns=i * ms)
                for i, times in enumerate(([1, 11, 311, 321], [312, 322]))]
        result = _summary(rows, [silence([10*ms, 300*ms, 10*ms], 100*ms),
                                 silence([10*ms], 100*ms)])
        self.assertEqual(result["overlap_ns"], 9*ms)
        self.assertEqual(result["either_fraction"], 0)
        self.assertEqual(result["first_full_excess_ns"], 200*ms)
        self.assertEqual(result["second_start_minus_first_longest_end_ns"], ms)

    def test_clock_override(self):
        code = ("def _boot_ns(): return time.clock_gettime_ns(time.CLOCK_BOOTTIME)\n"
                "def exchange(*, clock=_boot_ns): pass\n")
        _clock(code, "client.exchange()")
        with self.assertRaises(ValueError):
            _clock(code, "client.exchange(clock=other)")
        with self.assertRaises(ValueError):
            _clock(code.replace("CLOCK_BOOTTIME", "CLOCK_REALTIME"), "client.exchange()")

    @unittest.skipUnless(os.getenv("JOINT242_ROOT"), "requires closed pair archives")
    def test_closed_pair(self):
        rows = compare(os.environ["JOINT242_ROOT"])
        for key, overlap, full in (("A42", 364225773, 675193236), ("B48", 389543190, 375380784)):
            self.assertEqual(rows[key]["overlap_ns"], overlap)
            self.assertEqual(rows[key]["first_full_excess_ns"], full)
            self.assertGreater(rows[key]["second_start_minus_first_longest_end_ns"], 0)
            self.assertEqual(rows[key]["both_ns"], 0)
            self.assertEqual(rows[key]["either_ns"], 0)


if __name__ == "__main__":
    unittest.main()
