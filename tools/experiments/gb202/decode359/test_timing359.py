# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.timing359 import timing


def sample(cancel=False):
    gen = "a" * 32
    last = "0 0 0 90 0" if cancel else "50 55 70 90 61440"
    trace = (f"NDRAIN2 1 4 0 0 0 5 0 {gen}\n"
             f"NDRAIN2 2 14 0 0 0 15 0 {gen}\n"
             f"NPREP1 2 23 {gen}\n"
             f"NDRAIN2 3 34 0 0 0 35 0 {gen}\n")
    if not cancel:
        trace += "NRESUME1 4 70 50 0\n"
    trace += f"NDRAIN2 5 85 {last} {gen}\n"
    return dict(generation=gen, output=trace.encode(),
                commands={1: (1, 2, 0), 2: (11, 12, 0), 3: (31, 32, 0),
                          4: (41, 42, 1), 5: (80, 81, 0)})


class Timings(unittest.TestCase):
    def test_tail_and_ack_are_different(self):
        r = timing(sample(), revoke_ns=60)
        self.assertEqual((r["grant_to_admit_ns"], r["grant_to_completion_ns"]), (9, 29))
        self.assertEqual((r["revoke_to_ack_ns"], r["outstanding_ns"]), (30, 10))

    def test_no_resume(self):
        r = timing(sample(True), revoke_ns=60)
        self.assertIsNone(r["grant_to_completion_ns"])
        self.assertEqual(r["tiles"], 0)

    def test_wrong_binding(self):
        card = sample()
        for bad in (b"NPREP1 2 99", b"NPREP1 2 1", b"NPREP1 3 23", b"NPREP1 5 23"):
            with self.assertRaises(ValueError):
                timing(dict(card, output=card["output"].replace(b"NPREP1 2 23", bad)), revoke_ns=60)


if __name__ == "__main__":
    unittest.main()
