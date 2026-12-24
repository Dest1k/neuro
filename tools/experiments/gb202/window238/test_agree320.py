# SPDX-License-Identifier: MIT
"""Counter crossings on the same pair of legs, never individual token timestamps."""
from itertools import groupby
import json
from pathlib import Path
from random import Random
import unittest

if __package__:
    from .agree import agree
else:
    from agree import agree


def oracle(streams, limit):
    """Expand only small fixtures. A grouped observation can cross several levels."""
    last = streams[0][-1][1]
    assert last <= 192
    deltas = []
    for k in range(1, last + 1):
        a, b, c, d = (next(t for t, n in seq if n >= k) for seq in streams)
        deltas.append((b - a, d - c))
    late = [min(x, y) > limit for x, y in deltas]
    return (sum(late), sum(max(x, y) < -limit for x, y in deltas),
            sum(x * y < 0 for x, y in deltas),
            sum(min(x, y) for x, y in deltas if min(x, y) > limit),
            max((len(list(rows)) for flag, rows in groupby(late) if flag), default=0))


def observations(index, *, own=False, by_body=True):
    streams = []
    for number, a, b in ((301, "A48", "B59"), (318, "A52", "B63")):
        data = json.loads(Path(__file__).with_name(f"clients{number}-relative.json").read_bytes())
        for leg in (a, b):
            clients = data[leg]["clients"]
            if by_body:
                clients = sorted(clients, key=lambda row: row["marks_ns"]["body"])
            client = clients[index]
            offset = client["marks_ns"]["start"] if own else 0
            zero, *levels = client["usage_cumulative"]
            if zero != 0:
                raise ValueError
            streams.append(tuple((t - offset, n) for t, n in zip(client["chunk_ns"], levels, strict=True)))
    return streams


class Agreement(unittest.TestCase):
    def test_observed_levels(self):
        for index in (0, 1):
            streams = observations(index)
            for ms, expected in (
                (0, [(161, 0, 31, 766188949, 155), (168, 0, 24, 812140359, 167)]),
                (5, [(107, 0, 31, 585387061, 83), (113, 0, 24, 621454272, 95)]),
                (10, [(0, 0, 31, 0, 0), (0, 0, 24, 0, 0)]),
            ):
                answer = agree(*streams, ms * 1_000_000)
                self.assertEqual(answer, expected[index])
                self.assertEqual(answer, oracle(streams, ms * 1_000_000))

    def test_choice_of_origin_and_matching(self):
        self.assertEqual([agree(*observations(i, own=True), 5_000_000)[0] for i in (0, 1)], [107, 0])
        self.assertEqual([agree(*observations(i, by_body=False), 5_000_000)[0] for i in (0, 1)], [192, 0])
        for i in (0, 1):
            for own in (False, True):
                for order in (False, True):
                    streams = observations(i, own=own, by_body=order)
                    self.assertEqual(agree(*streams, 5_000_000), oracle(streams, 5_000_000))

    def test_unequal_batches_and_ties(self):
        rng = Random(320)
        for _ in range(320):
            last = rng.randrange(1, 49)
            streams = []
            for i in range(4):
                levels = [k for k in range(1, last) if rng.randrange(5) == 0] + [last]
                stamps = sorted(rng.randrange(12) for _ in levels)
                streams.append(tuple(zip(stamps, levels, strict=True)))
            limit = rng.randrange(7)
            self.assertEqual(agree(*streams, limit), oracle(streams, limit))

    def test_huge_jump_and_strict_threshold(self):
        high = 2**63 - 1
        a, b = ((0, high),), ((high, high),)
        self.assertEqual(agree(a, b, a, b, high - 1), (high, 0, 0, high * high, high))
        self.assertEqual(agree(a, b, a, b, high), (0,) * 5)
        self.assertEqual(agree(a, b, b, a, high), (0, 0, high, 0, 0))
        many = tuple((1, i) for i in range(1, 4097))
        self.assertEqual(agree(many, many, many, many, 0), (0,) * 5)

    def test_reject(self):
        ok = ((0, 2),)
        for bad in ((), list(ok), ([0, 2],), ((0,),), ((True, 2),), ((0, False),),
                    ((-1, 2),), ((2**63, 2),), ((0, 2**63),), ((0, 1),), ((0, 0), (1, 2)),
                    ((0, 2), (1, 2)), ((2, 1), (1, 2)), tuple((1, k) for k in range(1, 4098))):
            for i in range(4):
                streams = [ok] * 4
                streams[i] = bad
                with self.assertRaises(ValueError):
                    agree(*streams, 0)
        for bad in (-1, 2**63, False, 1.0):
            with self.assertRaises(ValueError):
                agree(ok, ok, ok, ok, bad)
