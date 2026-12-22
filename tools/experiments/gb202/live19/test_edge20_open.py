"""Synthetic open traffic. Never read a live table or count an open sample as idle."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edge20_open import open_topology20


HEADER = "sl local_address rem_address st\n"
ADDRESSES = {"listener": ("front", 30000), "engine": ("model", 30000),
             "star": ("0.0.0.0", 30000), "none": ("0.0.0.0", 0),
             "a": ("front", 1), "b": ("front", 2), "p": ("gateway", 3),
             "foreign": ("different", 4)}
BASE = ({7, 8}, {9, 10})


def tcp(src, dst, state, inode):
    return f"1: {src} {dst} {state} 00000001:00000002 0 0 0 0 {inode}\n"


class Open(unittest.TestCase):
    def setUp(self):
        self.host = HEADER + tcp("listener", "none", "0A", 9)
        self.model = HEADER + tcp("star", "none", "0A", 20)

    def check(self, left=BASE, right=BASE):
        return open_topology20(self.host, self.model, "front", "model", "gateway",
                               left, right, ADDRESSES.__getitem__)

    def test_partial_proof(self):
        self.host += tcp("a", "listener", "01", 7) + tcp("listener", "a", "01", 15)
        self.host += tcp("p", "engine", "01", 10)
        self.model += tcp("engine", "p", "01", 16)
        partial = (set(), {9})
        for left, right in ((BASE, BASE), (partial, BASE), (BASE, partial), (partial, partial)):
            row = self.check(left, right)
            self.assertEqual(row, dict(isolated=False, unmatched=0,
                                       unverified=0 if left == right == BASE else 2))

    def test_transition_does_not_hide_wrong_role(self):
        self.host += tcp("a", "listener", "02", 7) + tcp("b", "listener", "01", 10)
        self.assertRaises(ValueError, self.check, BASE, ({7}, {9}))

    def test_wrong_proxy(self):
        self.host += tcp("p", "engine", "01", 7)
        self.assertRaises(ValueError, self.check)

    def test_ambiguous_role_change(self):
        self.assertRaises(ValueError, self.check, BASE, ({7}, {9, 8}))

    def test_missing_stable_listener(self):
        self.assertRaises(ValueError, self.check, BASE, ({7}, {10}))
        self.model = HEADER
        self.assertRaises(ValueError, self.check)

    def test_duplicate_listener(self):
        self.host += tcp("listener", "none", "0A", 9)
        self.assertRaises(ValueError, self.check)

    def test_unmatched_and_unassigned(self):
        self.host += tcp("a", "listener", "04", 0)
        self.assertEqual(self.check(), dict(unverified=1, unmatched=1, isolated=False))

    def test_invalid_route(self):
        self.model += tcp("engine", "foreign", "01", 17)
        self.assertRaises(ValueError, self.check)

    def test_duplicate(self):
        self.host += tcp("a", "listener", "01", 7) * 2
        self.assertRaises(ValueError, self.check)

    def test_malformed(self):
        saved = self.host
        for row in ("1: a listener", tcp("a", "listener", "01", -1),
                    tcp("a", "listener", "FF", 7), tcp("a", "listener", "01", 7).replace(":", "!", 2)):
            self.host = saved + row
            self.assertRaises(ValueError, self.check)
