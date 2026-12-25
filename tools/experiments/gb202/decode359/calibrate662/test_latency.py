import unittest

from .latency import decode

GEN = "c" * 32
BASE = (b"NPANEL1 10 5 5\nNREADY1 2 123\nNDRAIN2 5\nNLAT661 " + GEN.encode()
        + b" 10 50 30 10 100 19 29\n")


class Latency(unittest.TestCase):
    def test_partition(self):
        out = decode(BASE, GEN, 20, 100)
        self.assertEqual(out["total"], 100)
        self.assertEqual(out["index_copy_in_issue"], 29)

    def test_records(self):
        for data in (BASE[:-1], BASE + BASE, BASE.replace(b" 19 ", b" 22 "),
                     BASE.replace(b" 30 ", b" 40 "), BASE.replace(b"NPANEL1", b"NPANEL2"),
                     BASE.replace(b" 5 5", b" 5 6"), BASE.replace(b"NDRAIN2", b""),
                     BASE.replace(b" 19 ", b" -1 "), BASE.replace(b" 19 ", b" 019 ")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                decode(data, GEN, 20, 100)
        with self.assertRaises(ValueError):
            decode(BASE, GEN, 20, 99)
        with self.assertRaises(ValueError):
            decode(BASE, "b" * 32, 20, 100)
