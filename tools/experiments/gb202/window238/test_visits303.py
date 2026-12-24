# SPDX-License-Identifier: MIT
"""Check four-rank short-circuit bounds and the two archived B59 polling intervals."""
from itertools import product
import json
from pathlib import Path
import unittest

if __package__:
    from .visits import visits
else:
    from visits import visits


MAX = (1 << 63) - 1
VALID = dict(total=17, ready=1, loops=2, read=(6, 2, 20), parse=(6, 3, 10), sleep=(1, 4, 0))


class Visits303(unittest.TestCase):
    def test_all_prefix_lengths_through_seven_passes(self):
        for loops in range(1, 8):
            # Each failed pass visits a nonempty prefix. The final pass
            # visits all ranks and never contributes to the requested count.
            feasible = {}
            for failed in product(range(1, 5), repeat=loops - 1):
                calls = sum(failed) + 4
                feasible.setdefault(calls, set()).add(failed.count(4))
            for calls in range(4 * loops + 2):
                with self.subTest(loops=loops, calls=calls):
                    args = (10, 1, loops, (calls, 2, 20), (calls, 3, 10), (loops - 1, 0, 0))
                    if calls not in feasible:
                        with self.assertRaises(ValueError):
                            visits(*args)
                        continue
                    actual = visits(*args)
                    self.assertIs(type(actual), tuple)
                    self.assertTrue(all(type(value) is int for value in actual))
                    counts = feasible[calls]
                    self.assertEqual(actual, (4, 10, min(counts), max(counts)))

    def test_poll301(self):
        report = json.loads(Path(__file__).with_name("fences301-relative.json").read_bytes())
        expected = [(1_701_145, 354_419, 0, 0), (1_607_304, 178_146, 0, 0)]
        for epoch, (fence, poll, answer) in enumerate(
                zip(report["fences"], report["poll301"], expected, strict=True), 1):
            marks = fence["marks"]
            self.assertEqual((marks["epoch"], poll["epoch"]), (epoch, epoch))
            total = marks["pause"][7] - marks["pause"][6]
            ready = marks["ready_ns"]
            # The ready subtotal here covers the polling loop only.
            exclusive = fence["parts_ns"]["progress"]
            self.assertEqual(total - ready, exclusive)
            read, parse, sleep = (tuple(poll[name]) for name in ("read", "parse", "sleep"))
            result = visits(total, ready, marks["loops"], read, parse, sleep)
            self.assertEqual(result, answer)
            self.assertEqual(result[0] + read[1] + parse[1] + sleep[1], exclusive)
            self.assertEqual(result[1] + parse[2], read[2])

    def test_numeric_domains(self):
        class IntSubclass(int):
            pass

        for key, original in VALID.items():
            for i, value in enumerate(original if isinstance(original, tuple) else (original,)):
                for bad in (-1, MAX + 1, False, True, float(value), IntSubclass(value), None):
                    with self.subTest(key=key, item=i, bad=repr(bad)):
                        replacement = (original[:i] + (bad,) + original[i+1:]
                                       if isinstance(original, tuple) else bad)
                        with self.assertRaises(ValueError):
                            visits(**{**VALID, key: replacement})

    def test_exact_triples(self):
        class TupleSubclass(tuple):
            pass

        for key in ("read", "parse", "sleep"):
            row = VALID[key]
            for bad in (None, list(row), TupleSubclass(row), row[:2], row + (0,)):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    visits(**{**VALID, key: bad})

    def test_invalid_accounting(self):
        for change in (dict(loops=0), dict(read=(5, 2, 20)), dict(parse=(7, 3, 10)),
                       dict(parse=(6, 3, 21)), dict(sleep=(0, 0, 0)), dict(sleep=(2, 4, 0)),
                       dict(sleep=(1, 4, 1)), dict(total=9), dict(ready=18)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                visits(**{**VALID, **change})
        with self.assertRaises(ValueError):
            visits(1, 0, 1, (4, 0, 0), (4, 0, 0), (0, 1, 0))

    def test_boundary_values(self):
        self.assertEqual(visits(0, 0, 1, (4, 0, 0), (4, 0, 0), (0, 0, 0)), (0, 0, 0, 0))
        self.assertEqual(visits(**{**VALID, "total": 10}), (0, 10, 0, 0))
        self.assertEqual(visits(MAX, MAX, MAX - 3, (MAX, 0, MAX), (MAX, 0, MAX),
                                (MAX - 4, 0, 0)), (0, 0, 0, 0))
        loops = MAX // 4
        self.assertEqual(visits(MAX, 0, loops, (4 * loops, 0, MAX), (4 * loops, 0, 0),
                                (loops - 1, 0, 0)), (MAX, MAX, loops - 1, loops - 1))


if __name__ == "__main__":
    unittest.main()
