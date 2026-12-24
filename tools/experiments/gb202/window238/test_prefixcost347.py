# SPDX-License-Identifier: MIT
"""Ordered effects and error precedence on complete and broken byte streams."""
from functools import partial
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as verify
from tools.experiments.gb202.window238 import prefixcost347, test_progress344 as prior


def unexpected_replay(*args):
    raise AssertionError("replayed full prefix")


candidate = partial(prefixcost347.parse, unexpected_replay, verify.require)


class PrefixCost(unittest.TestCase):
    def test_equal_keys_noncanonical_whitespace_and_error(self):
        raw = (b"NRESUME1 1 11 11 0\nNPROG1  20 4 0\nNRESUME1 1 12 12 0\n"
               b"NPROG1 19 5 0\nNRESUME1 1 99 99 0\n")
        expected = ((ValueError, ("non-monotonic progress",)), [(1, (12, 12))])
        for fn in (verify._progress, prior.candidate, candidate):
            self.assertEqual(prior.observe(fn, raw), expected)

    def test_late_errors(self):
        raw = b"".join(b"NPROG1 %d %d 0\n" % (i, i) for i in range(1500))
        for bad in (b"1", b"2 3 x", b"3 4 5 6", b"3 4 5 x", b"-1 2 0", b"700 2000 0",
                    b"1500 1498 0", b"1501 1500 1001", b"1 0 0 9 x", b"1_500 +1500 -2"):
            text = raw + b"NRESUME1 9 2 3 4\r\nNPROG1 " + bad + b"\rNRESUME1 9 8 7 6"
            with self.subTest(bad=bad):
                self.assertEqual(prior.observe(candidate, text), prior.observe(verify._progress, text))

    def test_reference_for_other_callers(self):
        fn = partial(prefixcost347.parse, verify._progress, verify.require)
        for raw, seed in ((b"NRESUME1 1 2 3 4", [(9, (8, 7))]), (bytearray(b"NPROG1 20 4 0"), [])):
            self.assertEqual(prior.observe(fn, raw, seed), prior.observe(verify._progress, raw, seed))


if __name__ == "__main__":
    unittest.main()
