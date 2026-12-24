# SPDX-License-Identifier: MIT
"""Differential checks against the unchanged B64 service parser."""
from hashlib import sha256
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import fleet_drain as original
from tools.experiments.gb202.window238.select336 import READER_SHA256, service_input


def relevant(data):
    return [line for line in data.splitlines(keepends=True)
            if any(tag in line for tag in (b"NPIPE", b"NDRAIN", b"NRESUME"))]


class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sha256(Path(original.__file__).read_bytes()).hexdigest() != READER_SHA256:
            raise ValueError("reader changed, re-evaluate the projection")

    def test_exact(self):
        for data in (b"", b"NPROG1 1 0 0\n", b"NDRAIN\nNRESUME\nNPIPE",
                     b"NPIPE\0NPIPE\nNPIPE\0NPIPE\n", b"fooNPIPE\nbar\nxxNDRAIN",
                     b"x\rNDRAIN\r\nNPIPE\n", b"\vfooNDRAIN\f", b"NRESUME\n"*4097,
                     b"NDRAIN"*4096+b"\nfoo\n", b"a\nNPIPE\nX\nNRESUME\nNDRAIN"):
            self.assertEqual(relevant(data), relevant(service_input(data)))
        self.assertEqual(service_input(b"NPROG1 0 0 0\nxNPIPE\nfoo\nNDRAIN"), b"xNPIPE\nNDRAIN")
        self.assertEqual(service_input(b"NPROG1 0 0 0\n"), b"")
        for data in (bytearray(), memoryview(b""), "", None):
            with self.assertRaises(ValueError):
                service_input(data)

    def test_generated(self):
        rng = random.Random(336)
        pieces = [b"", b"\x00", b"\n", b"\n\n", b"NPIPE", b"NRESUME", b"NDRAIN",
                  b"NPROG1 ", b"NDRA", b"IN", b"\xff", b"1 0 0\n"]
        for i in range(2048):
            data = b"".join(rng.choices(pieces, k=i % 61))
            self.assertEqual(relevant(data), relevant(service_input(data)))

    def test_service_verdict(self):
        def read(data, generation):
            try:
                return original._record_bytes(data, {1:(1, 2, 0), 2:(4, 5, 1)},
                                              shutdown_ns=10, generation=generation)
            except ValueError as exc:
                return type(exc), exc.args
        for generation in (None, "0"*32):
            drain = (b"NDRAIN1 1 2 0 0 0 3" if generation is None else
                     b"NDRAIN2 1 2 0 0 0 3 0 " + generation.encode())
            legal = (b"NPROG1 1 0 -1\n" + drain + b"\nNPROG1 3 0 0\n"
                     b"NRESUME1 2 8 6 0\nNPIPE1 CLOSED 11\n")
            self.assertIsInstance(read(legal, generation)[0], dict)
            for i in range(len(legal)+1):
                for data in (legal[:i], legal[:i]+b"NPIPE"+legal[i:],
                             legal[:i]+b"\r"+legal[i:], legal[:i]+b"\0"+legal[i:]):
                    self.assertEqual(read(data, generation), read(service_input(data), generation))
            for bad in (b" NDRAIN", b"garbageNPIPE\n", b"\x00NRESUME\n", drain):
                self.assertEqual(read(service_input(legal+bad), generation)[0], ValueError)


if __name__ == "__main__":
    unittest.main()
