# SPDX-License-Identifier: MIT
"""Synthetic, CPU-only checks of local decode attribution."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.overlap359 import summarize


GRID = 61440
CLOCK = "host:boot:monotonic"


def card(rank=0, attempts=1):
    generation = f"{rank+1:032x}"
    tiles = GRID * attempts
    last = "130 131 140" if attempts <= 1 else "210 211 220"
    output = (f"NDRAIN2 1 32 0 0 0 33 0 {generation}\n"
              "NRESUME1 2 140 130 0\n"
              f"NDRAIN2 3 260 {last} 270 {tiles} {generation}\n")
    return dict(uuid="GPU-" + f"{rank+1:032x}", clock_id=CLOCK, generation=generation,
                classified_tiles=tiles, output=output.encode(),
                commands={1: (30, 31, 0), 2: (110, 115, 10), 3: (250, 255, 0)})


def measure(rows, decode=(100, 240)):
    return summarize(rows, decode_ns=decode, elapsed_ns=(10, 410),
                     clock_id=CLOCK, tiles_per_attempt=GRID)


class Overlap359(unittest.TestCase):
    def test_exact_single_attempt_and_enclosed_span(self):
        x = measure({str(i): card(i, i + 1) for i in range(4)})
        self.assertTrue(x["work_on_each_gpu"])
        self.assertEqual([x["by_rank"][str(i)]["closed_tiles"] for i in range(4)],
                         [GRID, 2 * GRID, 3 * GRID, 4 * GRID])
        hashes = 10 * GRID * 524288
        self.assertEqual(x["elapsed_th_s"], Fraction(hashes, 400 * 1000))
        self.assertEqual(x["decode_th_s_lower"], Fraction(hashes, 140 * 1000))
        self.assertIsNone(x["pool_accepted_work"])
        self.assertIsNone(x["kernel_overlap_ns"])

    def test_grant_without_work_and_missing_drain(self):
        for keep in (1, 2):
            row = card(1)
            row["output"] = b"".join(row["output"].splitlines(True)[:keep])
            x = measure({"0": card(), "1": row})
            self.assertFalse(x["work_on_each_gpu"])
            self.assertEqual(x["by_rank"]["0"]["decode_tiles_lower"], GRID)
            self.assertIsNone(x["by_rank"]["1"]["decode_tiles_lower"])
            self.assertIsNone(x["decode_th_s_lower"])

    def test_callback_can_be_cancelled(self):
        x = measure({"0": card(0, 0), "1": card(1)})
        self.assertEqual(x["decode_tiles_lower"], GRID)
        self.assertFalse(x["work_on_each_gpu"])

    def test_half_open_and_crossing(self):
        for window in ((131, 240), (100, 140), (150, 200)):
            self.assertIsNone(measure({"0": card()}, window)["decode_tiles_lower"])
        self.assertEqual(measure({"0": card()}, (130, 141))["decode_tiles_lower"], GRID)

    def test_samples_subtract_boundary_attempt_and_never_add_to_drain(self):
        row = card(0, 5)
        rows = (f"NPROG1 145 {GRID} 10\nNPROG1 150 {GRID} 10\n"
                f"NPROG1 200 {4*GRID} 10\nNPROG1 235 {5*GRID} 0\n")
        row["output"] = row["output"].replace(b"NDRAIN2 3", rows.encode() + b"NDRAIN2 3")
        x = measure({"0": row}, (141, 215))
        self.assertIsNone(x["by_rank"]["0"]["closed_tiles"])
        self.assertEqual(x["decode_tiles_lower"], 2 * GRID)
        x = measure({"0": row}, (100, 230))
        self.assertEqual(x["by_rank"]["0"]["sampled_tiles_lower"], 2 * GRID)
        self.assertEqual(x["decode_tiles_lower"], 5 * GRID)

    def test_right_edge_is_excluded_from_samples(self):
        row = card(0, 5)
        samples = (f"NPROG1 145 {GRID} 10\nNPROG1 150 {GRID} 10\n"
                   f"NPROG1 200 {3*GRID} 10\nNPROG1 235 {5*GRID} 0\n")
        row["output"] = row["output"].replace(b"NDRAIN2 3", samples.encode() + b"NDRAIN2 3")
        self.assertEqual(measure({"0": row}, (141, 200))["decode_tiles_lower"], 0)
        self.assertEqual(measure({"0": row}, (141, 201))["decode_tiles_lower"], GRID)

    def test_capture_time_and_command_sequence_must_match(self):
        row = card()
        row["output"] = row["output"].replace(b"140 270", b"140 411")
        with self.assertRaises(ValueError):
            measure({"0": row})
        row = card()
        row["commands"][7] = (300, 301, 50)
        with self.assertRaises(ValueError):
            measure({"0": row})

    def test_renewal_and_new_span(self):
        row = card()
        row["commands"].update({4: (280, 281, 0), 5: (296, 297, 1), 6: (340, 341, 0)})
        g = row["generation"]
        row["output"] += (f"NDRAIN2 4 282 130 131 140 283 {GRID} {g}\n"
                          "NRESUME1 5 320 301 140\n"
                          f"NDRAIN2 6 342 301 305 320 343 {2*GRID} {g}\n").encode()
        row["classified_tiles"] = 2 * GRID
        self.assertEqual(measure({"0": row}, (100, 330))["decode_tiles_lower"], 2 * GRID)
        row["output"] = row["output"].replace(b"320 301 140", b"320 301 139")
        with self.assertRaises(ValueError):
            measure({"0": row})

    def test_no_aliases_or_cross_generation(self):
        for key, value in (("generation", "f"*32), ("clock_id", "host:boot:boottime"),
                           ("uuid", "00000000-0000-0000-0000-000000000001"),
                           ("classified_tiles", 0), ("classified_tiles", GRID+1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                measure({"0": card(), "1": dict(card(1), **{key: value})})
        with self.assertRaises(ValueError):
            measure({"0": card(), "1": dict(card(), uuid=card(1)["uuid"])})
        with self.assertRaises(ValueError):
            measure({"1": card()})

    def test_contradictions(self):
        for before, after in ((b"NRESUME1 2", b"NRESUME1 3"),
                              (b"140 130 0", b"140 130 12"),
                              (b"270 61440", b"270 122880"),
                              (b"NDRAIN2 3", b"NPROG1 200 122880 1\nNDRAIN2 3")):
            row = card()
            row["classified_tiles"] = 2 * GRID
            row["output"] = row["output"].replace(before, after)
            with self.subTest(after=after), self.assertRaises(ValueError):
                measure({"0": row})


if __name__ == "__main__":
    unittest.main()
