# SPDX-License-Identifier: MIT
"""Compare result, exception and ordered partial effects for the first pass."""
from functools import partial
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as verify
from tools.experiments.gb202.window238 import progress344

candidate = partial(progress344.parse, verify._progress)


def observe(fn, text, prior=()):
    resumes = dict(prior)
    try:
        value = fn(text, resumes)
    except Exception as exc:
        value = type(exc), exc.args
    return value, list(resumes.items())


class Dense(unittest.TestCase):
    def test_tokens343(self):
        stream = (b"NRESUME1 1 1 1 1\nNPROG1 10 5 0\n"
                  b"NPROG1 9 6 0\nNRESUME1 2 2 2 2\n")
        expected = ((ValueError, ("non-monotonic progress",)), [(1, (1, 1))])
        for fn in (verify._progress, candidate):
            self.assertEqual(observe(fn, stream), expected)

    def test_mixed_records(self):
        rng = random.Random(343)
        records = [b"", b"ignored", b"NPROG1 1 0 -2", b"NPROG1 3 2 1000",
                   b"NPROG1 5 3 -3", b"NPROG1 9 1 0", b"NPROG1 9 3 1001",
                   b"NPROG1 -1 0 0", b"NPROG1 1 -1 0", b"NPROG1 1 1", b"NPROG1 1 1 0 0",
                   b"NPROG1\t1 2 3", b"NPROG1  1_0 +3 -0", b"NPROG1 bad", b"NPROG1 1\x00 1 1",
                   b"NRESUME1 2 22 33 0", b"NRESUME1 1 5 4 3", b"NRESUME1 2 6 7 8",
                   b"NRESUME1 1 -1 9 2", b"NRESUME1 1 2 3", b"NRESUME1 1 2 3 00000000000000000000"]
        for _ in range(3000):
            text = b"".join(rng.choice(records) + rng.choice((b"\r", b"\n", b"\r\n", b""))
                            for _ in range(rng.randrange(16)))
            self.assertEqual(observe(candidate, text), observe(verify._progress, text))
        for text in records:
            prior = [(1, (3, 5))]
            self.assertEqual(observe(candidate, text, prior), observe(verify._progress, text, prior))


if __name__ == "__main__":
    unittest.main()
