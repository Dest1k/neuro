# SPDX-License-Identifier: MIT
"""Exact four-card arithmetic and end-to-end parsing of synthetic rows."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.bins248 import parse248
from tools.experiments.gb202.bins248.weighted_bins import from_outputs, weighted_bins
from tools.experiments.gb202.profile212.report import FIELDS, parse


def card(tiles, cost):
    sites = dict.fromkeys(parse248.SITES, (0,) * 5)
    sites["claim"] = (cost, 0, 0, 0, 0)
    return tiles, sites


def stream(done):
    # Every rank issued eight attempts. Only 'done' attempts contributed tiles.
    header = f"1 2001 8 {done * 61440}"
    full = dict.fromkeys(FIELDS, "0,0,0,0")
    full.update(loop="1,1000,1000,0", claim="1,26,26,0", batch_sync="1,1,1,0",
                batch_enqueue="8,8,1,0", rewrite="1,15,15,0",
                file_sync="2,10,7,0", directory_sync="2,6,4,0")
    profile = " ".join(f"{key}={value}" for key, value in sorted(full.items()))
    parts = []
    for site in parse248.SITES:
        times = (15, 3, 2, 7, 4) if site == "claim" else (0,) * 5
        names = (*parse248.FIELDS, "external_file_sync", "external_directory_sync")
        for key, time in zip(names, times, strict=True):
            parts.append(f"{site}.{key}={int(time > 0)},{time},{time},0")
    return f"NPROF1 {header} {profile}\nNBINS248 {header} {' '.join(parts)}\n".encode()


class Weighted(unittest.TestCase):
    def test_population_and_tie(self):
        cards = {i: card(i+1, (5, 4, 21, 28)[i]) for i in reversed(range(4))}
        original = deepcopy(cards)
        result = weighted_bins(cards)
        self.assertEqual(cards, original)
        self.assertEqual(result["mean"], Fraction(58, 10))
        self.assertNotEqual(result["mean"], Fraction(5 + 2 + 7 + 7, 4))
        self.assertEqual(result["sites"]["claim"], (Fraction(58, 10), 0, 0, 0, 0))
        self.assertEqual((result["rank"], result["worst"]), (2, 7))
        self.assertEqual(weighted_bins({i: card(1, 0) for i in range(4)})["rank"], 0)

    def test_exact_components(self):
        # The 31 ns difference is below float precision at this scale.
        cards = {i: card(2**60, 2**60) for i in range(4)}
        for site in parse248.SITES:
            cards[3][1][site] = tuple(range(5)) if site != "claim" else (2**60+1, 0, 0, 0, 0)
        data = weighted_bins(cards)
        self.assertEqual(data["rank"], 3)
        self.assertEqual(data["worst"], 1 + Fraction(31, 2**60))
        self.assertEqual(sum(sum(row) for row in data["sites"].values()), data["mean"])
        self.assertEqual(data["sites"]["other"][4], Fraction(1, 2**60))

    def test_invalid_inputs(self):
        class String(str):
            pass
        cards = {i: card(10, 2) for i in range(4)}
        _, sites = cards[0]
        bad_sites = {String(k): v for k, v in sites.items()}
        for bad in (None, {}, cards | {4: card(1, 0)}, {False: cards[0], **cards},
                    {**cards, 0: [10, sites]}, {**cards, 0: (10, {})},
                    {**cards, 0: (10, bad_sites)}, {**cards, 0: (10, sites | {"extra": (0,)*5})}):
            with self.assertRaises(ValueError):
                weighted_bins(bad)
        for tiles in (False, True, 0, -1, 1.0, "10"):
            with self.assertRaises(ValueError):
                weighted_bins(cards | {0: (tiles, sites)})
        for bad in ((0,)*4, [0]*5, (False, 0, 0, 0, 0), (0, -1, 0, 0, 0), (0, 0, 0.0, 0, 0)):
            with self.assertRaises(ValueError):
                weighted_bins(cards | {0: (1, sites | {"finish": bad})})

    def test_count_only_completed_tiles_and_disjoint_time(self):
        raw = {i: stream(i+1) for i in range(4)}
        profiles = [parse(data) for data in raw.values()]
        self.assertEqual(sum(p["issued"] for p in profiles), 32)
        total = sum(p["completed"] for p in profiles) * 61440
        self.assertEqual(total, 10 * 61440)
        result = from_outputs(raw)
        self.assertEqual(result["sites"]["claim"],
                         tuple(Fraction(v * 4, total) for v in (10, 3, 2, 7, 4)))
        self.assertEqual(result["mean"], Fraction(26 * 4, total))
        self.assertEqual((result["rank"], result["worst"]), (0, Fraction(26, 61440)))

    def test_unpaired_or_malformed_rows(self):
        raw = {i: stream(i+1) for i in range(4)}
        for bad in (None, bytearray(raw[0]), b"", stream(0), stream(9), raw[0] * 2,
                    raw[0].replace(b"61440", b"122880", 1),
                    raw[0].replace(b"claim.rewrite=1,15,15,0", b"claim.rewrite=1,14,14,0")):
            with self.assertRaises(ValueError):
                from_outputs(raw | {0: bad})
        with self.assertRaises(ValueError):
            from_outputs({i: raw[i] for i in range(3)})


if __name__ == "__main__":
    unittest.main()
