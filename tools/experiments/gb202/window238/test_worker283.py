# SPDX-License-Identifier: MIT
"""Recompute B53 from published offsets and local counts.

CLOCK_BOOTTIME starts at the first fresh88 sample. Worker perf_counter_ns
starts at the first published frame. FRAME282 uses a third local origin
on the same worker clock at the start of the final HOLD frame. Keep the
two clocks independent and the unavailable until deadline unknown.
"""
from fractions import Fraction
import json
from pathlib import Path
import unittest

if __package__:
    from .frame_margins import frame_margins
else:
    from frame_margins import frame_margins


DATA = json.loads(Path(__file__).with_name("worker283-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker283(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 62_556_960)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 14_018_713)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 1_065_596)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 15_084_309)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 57_273_249)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 43_290_091)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 39)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_480_154_548)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1_954_703)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (1_959_471, 2_758_856)[j])
            self.assertEqual(read - request, (2_041_668, 2_846_452)[j])
            for rank in RANKS:
                self.assertLessEqual(max(request, rank["hold_done_ns"]), rank["ack_ns"][j])
                self.assertLessEqual(rank["ack_ns"][j], rank["read_ns"][j])
                self.assertLess(rank["read_ns"][j], PERF["last_hold_frame_ns"])

    def test_resume_and_frame282(self):
        end = PERF["request_end_ns"]
        hold = PERF["last_hold_frame_ns"]
        resume = PERF["resume265_ns"]
        m = DATA["margins_input"]
        self.assertEqual(m["hold"], 0)
        self.assertEqual(m["fresh"] + hold, resume["fresh_begin"])
        self.assertEqual(m["frame"] + hold, resume["check1"])
        self.assertIsNone(m["until"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], False)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (136_941_375, 120_579_024, 186_910_722, None))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 77_307_898)
        self.assertEqual(offsets[-1] - end, 90_397_176)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [105_067_900, 97_302_952, 98_863_825, 97_900_604])
        for r, (_, finish), row in zip(RANKS, writes, checked["rows"], strict=True):
            self.assertEqual(row, (350_000_000 - finish, m["fresh"] + 200_000_000 - finish,
                                   m["frame"] + 200_000_000 - finish, None))
            self.assertLessEqual(hold + finish, r["resume_admitted_ns"])
            self.assertLessEqual(r["resume_admitted_ns"], r["resume_done_ns"])
            self.assertLess(r["resume_done_ns"], r["final_done_ns"])

    def test_local_classification(self):
        self.assertTrue(DATA["verification"]["worker_replayed"])
        for flag in ("every_miss_recomputed", "full_unique_credit", "independent_credit",
                     "pool_acceptance_checked", "cancelled_count_checked"):
            self.assertIs(DATA["verification"][flag], False)
        for r in RANKS:
            ledger = r["ledger"]
            completed = ledger["folded_misses"] + ledger["folded_locally_accepted"] + ledger["tail_misses"]
            cancelled = ledger["folded_cancelled"] + ledger["tail_cancelled_excluded"]
            self.assertEqual(ledger["reservations"], completed + cancelled)
            self.assertEqual(r["classified_completions"], completed)
            self.assertEqual(r["classified_cancelled"], cancelled)
            self.assertEqual(r["local_receipts_verified"], ledger["folded_locally_accepted"])
        for key in ("classified_tiles", "classified_cancelled", "classified_completions", "local_receipts_verified"):
            self.assertEqual(COUNTS[key], sum(r[key] for r in RANKS))
        self.assertEqual((COUNTS["classified_tiles"], COUNTS["classified_completions"],
                          COUNTS["classified_cancelled"], COUNTS["local_receipts_verified"]),
                         (117_071_953_920, 1_905_468, 324, 1))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 19)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 305)

    def test_classified_rates(self):
        tile = COUNTS["tile_rows"] * COUNTS["tile_cols"]
        scale = tile * COUNTS["K"]
        self.assertEqual(scale, 524_288)
        rates = []
        for r in RANKS:
            self.assertEqual(r["classified_tiles"] * tile,
                             r["classified_completions"] * COUNTS["rows"] * COUNTS["cols"])
            active = ((r["hold_done_ns"] - r["first_admitted_ns"])
                      + (r["final_done_ns"] - r["resume_admitted_ns"]))
            self.assertEqual(active, r["active_ns"])
            rates.append(Fraction(r["classified_tiles"] * scale, active * 1_000))
        self.assertEqual([round(float(x), 6) for x in rates], [214.692542, 210.640478, 214.230896, 216.113097])
        self.assertAlmostEqual(float(sum(rates)), 855.677013385, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_821_289_727)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 798.989717498, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_434_555_092, 392_497_224))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 854.659773929, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 833.585185283, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 854.544612339, places=9)


if __name__ == "__main__":
    unittest.main()
