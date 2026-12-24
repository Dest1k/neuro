# SPDX-License-Identifier: MIT
"""Recompute B63 using local classifications and relative clock samples.

The fresh88 trace uses CLOCK_BOOTTIME. All worker marks use perf_counter_ns
from the first frame, except FRAME282 offsets from the last HOLD frame.
Calendar time here spans the worker trace, including pauses and shutdown.
"""
from fractions import Fraction
import json
from pathlib import Path
import unittest

if __package__:
    from .frame_margins import frame_margins
else:
    from frame_margins import frame_margins


DATA = json.loads(Path(__file__).with_name("worker318-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


def rates(data):
    """Return per-rank active rates and the fleet elapsed rate in TH/s."""
    counts = data["counts"]
    perf = data["perf_from_first_frame"]
    scale = counts["tile_rows"] * counts["tile_cols"] * counts["K"]
    active = [Fraction(r["classified_tiles"] * scale, r["active_ns"] * 1000)
              for r in perf["ranks"]]
    elapsed = perf["writer_closed_ns"] - perf["first_frame_ns"]
    return active, Fraction(counts["classified_tiles"] * scale, elapsed * 1000)


class Worker318(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual((boot["begin"], boot["end"]), (0, 64_497_858))
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["status_before"] - boot["engine_start"], 17_689_243)
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 14_329_769)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 1_064_252)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 59_196_036)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 44_928_588)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 37)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_321_356_691)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 2_044_596)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (2_049_132, 1_990_288)[j])
            self.assertEqual(read - request, (2_124_708, 2_071_216)[j])
            self.assertEqual([r["read_ns"][j] - r["ack_ns"][j] for r in RANKS],
                             ([75_576, 165_622, 188_851, 191_644],
                              [80_370, 96_552, 80_928, 74_484])[j])
            for r in RANKS:
                self.assertLessEqual(max(request, r["hold_done_ns"]), r["ack_ns"][j])
                self.assertLessEqual(r["ack_ns"][j], r["read_ns"][j])
                self.assertLess(r["read_ns"][j], (second, PERF["last_hold_frame_ns"])[j])
        for r in RANKS:
            self.assertEqual(r["hold_tiles"], r["second_hold_tiles"])

    def test_resume_and_frame282(self):
        end = PERF["request_end_ns"]
        hold = PERF["last_hold_frame_ns"]
        resume = PERF["resume265_ns"]
        m = DATA["margins_input"]
        self.assertEqual(m["hold"], 0)
        self.assertEqual(m["fresh"] + hold, resume["fresh_begin"])
        self.assertEqual(m["frame"] + hold, resume["check1"])
        self.assertEqual(m["until"] - m["fresh"], 14_271_327_948)
        self.assertGreater(m["until"] + hold, PERF["writer_closed_ns"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], True)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (154_982_091, 119_882_635, 188_146_055, 14_191_210_583))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["isolation_start"],
                 resume["engine_start"], resume["isolation_end"], resume["engine_end"],
                 resume["fresh_end"], resume["ready"], resume["check1"], resume["extend"],
                 resume["check2"], resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 80_493_700)
        self.assertEqual(offsets[-1] - end, 92_347_645)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [100_803_896, 101_445_016, 98_041_841, 99_402_954])
        for r, (_, finish), row in zip(RANKS, writes, checked["rows"], strict=True):
            self.assertEqual(row, (350_000_000 - finish, m["fresh"] + 200_000_000 - finish,
                                   m["frame"] + 200_000_000 - finish, m["until"] - finish))
            self.assertGreater(min(row), 0)
            # For these four writes admission follows the sender's upper sample.
            self.assertLessEqual(hold + finish, r["resume_admitted_ns"])
            self.assertLessEqual(r["resume_admitted_ns"], r["resume_done_ns"])
            self.assertLess(r["resume_done_ns"], r["final_done_ns"])

    def test_local_classification(self):
        for flag in ("worker_replayed", "folded_totals_checked"):
            self.assertIs(DATA["verification"][flag], True)
        for flag in ("every_miss_recomputed", "full_unique_credit", "independent_credit",
                     "pool_acceptance_checked", "cancelled_count_checked", "checked_all_slots",
                     "archived_attempt_details_available"):
            self.assertIs(DATA["verification"][flag], False)
        for r in RANKS:
            ledger = r["ledger"]
            accepted = ledger["folded_locally_accepted"] + ledger["tail_accepted"]
            completed = ledger["folded_misses"] + accepted + ledger["tail_misses"]
            cancelled = ledger["folded_cancelled"] + ledger["tail_cancelled_excluded"]
            self.assertEqual(ledger["unclassified_retired_slots"], 0)
            self.assertEqual(ledger["retired_slots"], ledger["folded_misses"] +
                             ledger["folded_locally_accepted"] + ledger["folded_cancelled"])
            self.assertEqual(ledger["reservations"], completed + cancelled)
            self.assertEqual(r["classified_completions"], completed)
            self.assertEqual(r["classified_cancelled"], cancelled)
            self.assertEqual(r["local_receipts_verified"], accepted)
        for key in ("classified_tiles", "classified_cancelled", "classified_completions",
                    "local_receipts_verified"):
            self.assertEqual(COUNTS[key], sum(r[key] for r in RANKS))
        self.assertEqual((COUNTS["classified_tiles"], COUNTS["classified_completions"],
                          COUNTS["classified_cancelled"], COUNTS["local_receipts_verified"]),
                         (116_838_543_360, 1_901_669, 315, 4))
        self.assertEqual([r["local_receipts_verified"] for r in RANKS], [1, 0, 1, 2])
        self.assertEqual([r["ledger"]["tail_misses"] for r in RANKS], [0, 32, 0, 0])
        self.assertEqual([r["ledger"]["folded_cancelled"] for r in RANKS], [95, 92, 64, 64])
        self.assertEqual(sum(r["ledger"]["folded_misses"] for r in RANKS), 1_901_633)
        self.assertEqual(sum(r["ledger"]["reservations"] for r in RANKS), 1_901_984)
        for key in ("tail_accepted", "tail_cancelled_excluded"):
            self.assertEqual([r["ledger"][key] for r in RANKS], [0] * 4)

    def test_active_and_elapsed_rates(self):
        tile = COUNTS["tile_rows"] * COUNTS["tile_cols"]
        scale = tile * COUNTS["K"]
        self.assertEqual(scale, 524_288)
        for r in RANKS:
            self.assertEqual(r["classified_tiles"] * tile,
                             r["classified_completions"] * COUNTS["rows"] * COUNTS["cols"])
            self.assertEqual(r["classified_tiles"], r["hold_tiles"] + r["resumed_tiles"])
            before = r["hold_done_ns"] - r["first_admitted_ns"]
            after = r["final_done_ns"] - r["resume_admitted_ns"]
            self.assertGreater(min(before, after), 0)
            self.assertEqual(before + after, r["active_ns"])
        self.assertEqual(PERF["first_frame_ns"], 0)
        self.assertEqual(PERF["writer_closed_ns"], 76_448_065_591)
        active, elapsed = rates(DATA)
        self.assertEqual([round(float(x), 6) for x in active],
                         [216.749217, 210.438945, 211.091134, 217.906113])
        self.assertAlmostEqual(float(sum(active)), 856.185408522, places=9)
        self.assertAlmostEqual(float(elapsed), 801.289682709, places=9)

    def test_shared_intervals(self):
        # Shared intervals include the skew between cards at each boundary.
        first = min(r["first_admitted_ns"] for r in RANKS)
        held = max(r["hold_done_ns"] for r in RANKS)
        resumed = min(r["resume_admitted_ns"] for r in RANKS)
        last = max(r["final_done_ns"] for r in RANKS)
        before, after = held - first, last - resumed
        self.assertEqual((before, after), (71_233_791_424, 380_065_694))
        self.assertEqual((first, resumed - held, PERF["writer_closed_ns"] - last),
                         (1_649_886_745, 2_413_685_122, 770_636_606))
        scale = COUNTS["tile_rows"] * COUNTS["tile_cols"] * COUNTS["K"]
        pre = sum(r["hold_tiles"] for r in RANKS) * scale
        post = sum(r["resumed_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(pre / (before * 1000), 855.457774128, places=9)
        self.assertAlmostEqual(post / (after * 1000), 840.764035973, places=9)
        self.assertAlmostEqual((pre + post) / ((before + after) * 1000), 855.379792212, places=9)

    def test_change_from_b59(self):
        # Run-to-run differences alone cannot identify a treatment effect.
        old = json.loads(Path(__file__).with_name("worker301-relative.json").read_bytes())
        active, elapsed = rates(DATA)
        previous, prior_elapsed = rates(old)
        self.assertAlmostEqual(float(sum(active) - sum(previous)), 2.625450310, places=9)
        self.assertAlmostEqual(float(elapsed - prior_elapsed), 5.083007577, places=9)


if __name__ == "__main__":
    unittest.main()
