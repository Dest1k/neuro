# SPDX-License-Identifier: MIT
"""Recompute B57 from published offsets and local counts.

CLOCK_BOOTTIME starts at the first fresh88 sample. Worker perf_counter_ns
starts at the first published frame. FRAME282 uses a third local origin
on the same worker clock at the start of the final HOLD frame. Keep the
two clocks independent. Use the archived worker deadline for all four writes.
"""
from fractions import Fraction
import json
from pathlib import Path
import unittest

if __package__:
    from .frame_margins import frame_margins
else:
    from frame_margins import frame_margins


DATA = json.loads(Path(__file__).with_name("worker294-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker294(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 62_620_594)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["status_before"] - boot["engine_start"], 17_760_827)
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 13_340_647)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 1_044_692)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 14_385_339)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 57_512_711)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 44_223_696)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 37)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_309_668_246)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 2_029_927)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (2_046_111, 1_894_845)[j])
            self.assertEqual(read - request, (2_119_707, 2_117_827)[j])
            # Measure each rank independently. The difference between the
            # two maxima need not equal the longest stamp-to-read delay.
            self.assertEqual([r["read_ns"][j] - r["ack_ns"][j] for r in RANKS],
                             ([162_989, 102_140, 141_013, 73_596],
                              [620_606, 469_024, 424_058, 222_982])[j])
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
        self.assertEqual(m["until"], 14_342_567_895)
        self.assertEqual(m["until"] - m["fresh"], 14_195_106_231)
        self.assertGreater(m["until"] + hold, PERF["writer_closed_ns"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], True)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (123_617_347, 121_079_011, 187_537_993, 14_116_185_242))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 79_995_448)
        self.assertEqual(offsets[-1] - end, 92_457_455)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [99_722_782, 107_834_054, 100_390_435, 98_868_688])
        # fanout brackets send() with two clock samples. The consumer may
        # observe the message before the sender takes its upper sample.
        # All four admissions here occur after that upper sample.
        self.assertEqual([r["resume_admitted_ns"] - (hold + finish)
                          for r, (_, finish) in zip(RANKS, writes, strict=True)],
                         [3_775_052, 11_447_485, 4_226_512, 2_681_884])
        for r, (start, finish), row in zip(RANKS, writes, checked["rows"], strict=True):
            self.assertEqual(row, (350_000_000 - finish, m["fresh"] + 200_000_000 - finish,
                                   m["frame"] + 200_000_000 - finish, m["until"] - finish))
            self.assertGreater(min(row), 0)
            self.assertLessEqual(hold + start, r["resume_admitted_ns"])
            self.assertLessEqual(hold + finish, r["resume_done_ns"])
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
                         (117_228_503_040, 1_908_016, 368, 4))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 32)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 336)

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
        self.assertEqual([round(float(x), 6) for x in rates], [216.091554, 213.706144, 210.719635, 216.424086])
        self.assertAlmostEqual(float(sum(rates)), 856.941418969, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_552_820_710)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 802.863915814, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_431_901_120, 397_461_349))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 855.785082923, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 833.142591990, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 855.659792726, places=9)


if __name__ == "__main__":
    unittest.main()
