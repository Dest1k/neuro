# SPDX-License-Identifier: MIT
"""Synthetic byte cuts at the final sample of each rank. No operator imports."""
import inspect
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import closed314, poll301, progress299
from tools.experiments.gb202.window238.test_advance290 import parser, pinned

B59 = os.getenv("WINDOW238_B59")
RANKS = ("0", "1", "2", "3")
ONE = b"NPROG1 10 5 0\n"
TWO = ONE + b"NPROG1 11 6 1000\n"


class Complete(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(parser(Path(__file__).resolve().parents[3]))
        cls.source = inspect.getsource(progress299.progress299)
        scope = {"advance": progress299.advance}
        exec(closed314._check_end(cls.source), scope)
        cls.fixed = staticmethod(scope["progress299"])

    def probe(self, fn, rank, cut, prior, edge=10):
        visits = []

        def read(key):
            visits.append(key)
            return cut if key == rank else TWO

        result = fn(RANKS, edge, prior, lambda raw, _: self.parse(raw), read)
        return result, visits

    def test_numeric_tail_can_finish_the_old_wait_on_any_rank(self):
        for i, rank in enumerate(RANKS):
            for tail in (b"1", b"10", b"100", b"1000", b"1000\r"):
                with self.subTest(rank=rank, tail=tail):
                    cut = ONE + b"NPROG1 11 6 " + tail
                    self.assertEqual(self.probe(progress299.progress299, rank, cut, {}),
                                     (True, list(RANKS)))
                    prior = {}
                    self.assertEqual(self.probe(self.fixed, rank, cut, prior),
                                     (False, list(RANKS[:i+1])))
                    self.assertEqual(prior[rank][0], cut)
                    closed = TWO if tail[-1:] != b"\r" else cut + b"\n"
                    self.assertEqual(self.probe(self.fixed, rank, closed, prior),
                                     (True, list(RANKS)))
                    self.assertEqual(prior[rank][4], 2)

    def test_fragment_after_two_complete_samples(self):
        prior = {}
        cut = TWO + b"NPRO"
        self.assertFalse(self.probe(self.fixed, "3", cut, prior)[0])
        self.assertTrue(self.probe(self.fixed, "3", cut + b"G1 12 6 0\n", prior)[0])

    def test_preserve_prefix_and_parser_failures(self):
        cut = ONE + b"NPROG1 11 6 1"
        for changed in (ONE, cut[:-1] + b"0\n", cut + b"x\n", cut + b"001\n",
                        cut + b"\nNPROG1 11 6 0\n", cut + b"\nNPROG1 12 4 0\n"):
            prior = {}
            self.assertFalse(self.probe(self.fixed, "3", cut, prior)[0])
            with self.assertRaises(ValueError):
                self.probe(self.fixed, "3", changed, prior)
        prior = {}
        self.assertFalse(self.probe(self.fixed, "0", cut, prior)[0])
        with self.assertRaises(ValueError):
            self.probe(self.fixed, "0", TWO, prior, edge=11)
        with self.assertRaises(ValueError):
            self.probe(self.fixed, "3", ONE + b"NPROG1 11 6", {})

    def test_closed_samples_keep_order_and_edge(self):
        for rank in RANKS:
            for raw in (b"", ONE, TWO, b"NPROG1 9 2 0\n" + ONE, TWO + b"other\n"):
                for edge in (9, 10, 11, 12):
                    self.assertEqual(self.probe(self.fixed, rank, raw, {}, edge),
                                     self.probe(progress299.progress299, rank, raw, {}, edge))

    def test_unknown_worker(self):
        with self.assertRaises(ValueError):
            closed314.worker(self.source)

    @unittest.skipUnless(B59, "requires archived B59 release")
    def test_worker_diff_is_confined_to_predicate(self):
        raw = pinned(Path(B59) / "release" / "worker25.py", poll301.WORKER)
        old = raw.decode()
        self.assertEqual(old.count(self.source), 1)
        self.assertIn(inspect.getsource(progress299.advance), old)
        new = closed314.worker(old)
        self.assertNotEqual(old, new)
        self.assertEqual(old.replace(self.source, closed314._check_end(self.source)), new)
        with self.assertRaises(ValueError):
            closed314.worker(new)
