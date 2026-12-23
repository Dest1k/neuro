# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stock_wait132 import use_full_interval


SAMPLE = """
def observe():
    end=_g3clock()+1_200_000_000
    seen = []
    while _g3clock()<end and len(seen)<10:
        seen.append(sample())
        if seen[-1] and _g3clock()<end:
            return len(seen)
        time.sleep(.025)
    raise RuntimeError("unconfirmed stock handoff")
"""


class BoundedObservation(unittest.TestCase):
    def setUp(self):
        self.now = 0

    def sleep(self, seconds):
        self.assertEqual(seconds, .025)
        self.now += 25_000_000

    def run_sample(self, at):
        source = use_full_interval(SAMPLE)
        scope = dict(time=self, _g3clock=lambda: self.now, sample=lambda: self.now >= at)
        exec(source, scope)
        return scope["observe"]()

    def test_fast(self):
        self.assertEqual(self.run_sample(0), 1)
        self.assertEqual(self.now, 0)

    def test_after_ten_samples(self):
        self.assertEqual(self.run_sample(400_000_000), 17)
        self.assertEqual(self.now, 400_000_000)

    def test_deadline(self):
        with self.assertRaises(RuntimeError):
            self.run_sample(1_200_000_000)
        self.assertEqual(self.now, 1_200_000_000)

    def test_unexpected_template(self):
        for changed in (SAMPLE*2, SAMPLE.replace("1_200", "4_200"),
                        SAMPLE.replace("sleep(.025)", "sleep(0)"), use_full_interval(SAMPLE)):
            with self.assertRaises(ValueError):
                use_full_interval(changed)


if __name__ == "__main__":
    unittest.main()
