"""Offline tests using aggregate counters. No service access."""
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from decode_rate import decode_rate


def metrics(n, prompts, outputs, seconds):
    return dict(prompt_tokens_total=str(prompts), generation_tokens_total=str(outputs),
                request_generation_tokens_sum=str(outputs),
                request_generation_tokens_count=str(n), request_decode_time_seconds_count=str(n),
                num_preemptions_total="0.0", request_decode_time_seconds_sum=seconds)


class DecodeRate(unittest.TestCase):
    def test_exit96(self):
        source = here.parents[3] / "docs/gb202-scale26-exit96-result-20261223.json"
        data = json.loads(source.read_text())["series"]
        for leg, chunks, ticks in [("A21", 32, 34109653501), ("B18", 33, 41890674701)]:
            row = data[leg]
            self.assertEqual(row["chunks"], chunks)
            self.assertEqual(row["usage"], [371, 192])
            self.assertEqual(decode_rate([row["usage"]], row["engine_delta"]),
                             Fraction(191 * 10**11, ticks))

    def test_multiple_requests(self):
        delta = metrics(2, 8, 11, "3.75e-2")
        usage = [[1, 1], [7, 10]]
        before = delta.copy()
        self.assertEqual(decode_rate(usage, delta), Fraction(240))
        self.assertEqual(usage, [[1, 1], [7, 10]])
        self.assertEqual(before, delta)
        self.assertIsNone(decode_rate([[2, 1]] * 8, metrics(8, 16, 8, "0")))

    def test_inconsistent(self):
        valid = metrics(1, 1, 2, "0.5")
        for key in valid:
            for value in (None, 42, False, "NaN", "inf", "1/2", "-1", "1_0", "", "3x"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    decode_rate([[1, 2]], {**valid, key: value})
            with self.assertRaises(ValueError):
                decode_rate([[1, 2]], {k: v for k, v in valid.items() if k != key})
            if not key.endswith("seconds_sum"):
                with self.assertRaises(ValueError):
                    decode_rate([[1, 2]], {**valid, key: "9"})
        for tokens, seconds in [(1, "1"), (2, "0")]:
            with self.assertRaises(ValueError):
                decode_rate([[1, tokens]], metrics(1, 1, tokens, seconds))
        for bad in [None, [], [[1, 2]] * 9, [[True, 2]], [[1, 2.0]], [[0, 2]],
                    [(1, 2)], [[1]], [[1, 2, 0]], [[1, 0]]]:
            with self.assertRaises(ValueError):
                decode_rate(bad, valid)


if __name__ == "__main__":
    unittest.main()
