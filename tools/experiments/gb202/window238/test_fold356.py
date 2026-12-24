# SPDX-License-Identifier: MIT
"""Compare first reads and their continuation to the unchanged progress299 path."""
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as audit
from tools.experiments.gb202.window238.advance import advance
from tools.experiments.gb202.window238.fold356 import first
from tools.experiments.gb202.window238.test_advance290 import parser


def outcome(function, *args):
    try:
        return function(*args)
    except ValueError as exc:
        return type(exc), exc.args


class FirstRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(parser(Path(__file__).resolve().parents[3]))

    def compare(self, raw, edge):
        expected = outcome(advance, self.parse, None, raw, edge)
        actual = outcome(first, raw, edge, audit.require)
        self.assertEqual(actual, expected, (raw, edge))
        return actual

    def test_strict_inputs_preserve_error_arguments(self):
        class Stamp(int):
            pass

        class Buffer(bytes):
            pass

        for raw in (None, "", bytearray(), memoryview(b""), Buffer()):
            self.assertEqual(self.compare(raw, 0), (ValueError, ()))
        for edge in (-1, True, False, 1.0, "0", None, Stamp(0)):
            self.assertEqual(self.compare(b"NPROG1 bad", edge), (ValueError, ()))

    def test_edges_and_ignored_lines(self):
        raw = b"NPROG1\t1 1 1\r\n NPROG1 bad\nNRESUME1 1 10 5 0\nNRESUME1 bad\n\xff"
        self.assertEqual(self.compare(raw, 0), (raw, 0, None, None, 0))
        raw += b"\rNPROG1 0 0 -2\r\nNPROG1 1 0 1000\nNPROG1 +2 2 0\nNPROG1 3 2 0"
        for edge in range(5):
            self.assertEqual(self.compare(raw, edge), (raw, edge, 3, 2, 4-edge))

    def test_first_failure_including_after_ready(self):
        ready = b"NPROG1 0 2 -2\nNPROG1 3 3 1000\n"
        tails = (b"", b"4 3", b"4 3 0 7", b"4 3 0 x", b"4 3 0 7 x", b"4 x y",
                 b"-1 3 0", b"4 -1 0", b"3 3 -3", b"4 3 1001", b"3 4 0", b"5 2 0")
        for a, b in product(tails, repeat=2):
            result = self.compare(ready + b"NPROG1 " + a + b"\nNPROG1 " + b, 0)
            self.assertIs(result[0], ValueError)

    def test_every_prefix_and_next_read(self):
        raw = (b"NPROG1 2 1 -2\nNRESUME1 1 10 5 0\nNPROG1 3 2 1000\r\n"
               b"NPROG1 10 3 999\nNPROG1 12 4 0\n")
        for end, edge in product(range(len(raw)+1), (0, 3, 10, 11, 12, 2**64)):
            state = self.compare(raw[:end], edge)
            if state[0] is not ValueError:
                self.assertEqual(advance(self.parse, state, raw, edge),
                                 advance(self.parse, None, raw, edge))

    def test_audit_needs_separate_evidence(self):
        raw = b"NPROG1 2 1 0\nNRESUME1 1 10 5 0\n"
        self.compare(raw, 2)
        resumes = {}
        self.assertEqual(audit._progress(raw, resumes), [(2, 1, 0)])
        self.assertEqual(resumes, {1: (5, 10)})


if __name__ == "__main__":
    unittest.main()
