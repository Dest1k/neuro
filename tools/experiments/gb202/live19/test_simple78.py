"""Synthetic evidence for removing only the duplicate open preliminary read."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from direct_series import owners_verified
from edge20_open import open_topology20
from test_edge20_open import ADDRESSES, BASE, HEADER, tcp


class Simple78(unittest.TestCase):
    def setUp(self):
        self.host = HEADER + tcp("listener", "none", "0A", 9)
        self.model = HEADER + tcp("star", "none", "0A", 20)

    def open_read(self, left=BASE, right=BASE):
        return open_topology20(self.host, self.model, "front", "model", "gateway",
                               left, right, ADDRESSES.__getitem__)

    def strict_read(self, left=BASE, right=BASE):
        return owners_verified(self.host, self.model, "front", "model",
                               left[0] & right[0], left[1] & right[1],
                               ADDRESSES.__getitem__)

    def add_short_connection(self):
        self.host += tcp("a", "listener", "01", 7)
        self.host += tcp("listener", "a", "01", 15)

    def test_duplicate_open_read_adds_no_isolation_evidence(self):
        self.add_short_connection()
        partial = (set(), {9})
        first = self.open_read(partial, partial)
        second = self.open_read(partial, partial)
        self.assertEqual(first, second)
        self.assertEqual(first, {"unverified": 1, "unmatched": 0, "isolated": False})

    def test_structural_fault_is_kept_in_single_open_read(self):
        self.model = HEADER
        with self.assertRaisesRegex(ValueError, "listeners"):
            self.open_read()

    def test_closed_strict_check_rejects_short_sender_then_rebases_after_drain(self):
        self.add_short_connection()
        partial = (set(), {9})
        self.assertFalse(self.strict_read(partial, partial))
        self.host = HEADER + tcp("listener", "none", "0A", 9)
        self.model = HEADER + tcp("star", "none", "0A", 20)
        empty = (set(), {9})
        self.assertTrue(self.strict_read(empty, empty))
        self.assertEqual(self.open_read(empty, empty),
                         {"unverified": 0, "unmatched": 0, "isolated": False})


if __name__ == "__main__":
    unittest.main()
