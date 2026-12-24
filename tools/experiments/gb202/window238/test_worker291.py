# SPDX-License-Identifier: MIT
"""Recompute B56 from published offsets and local counts.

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


DATA = json.loads(Path(__file__).with_name("worker291-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker291(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 61_668_598)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["status_before"] - boot["engine_start"], 17_075_948)
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 14_240_140)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 930_441)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 15_170_581)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 56_648_932)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 42_611_039)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 42)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_588_504_990)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1_135_325)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (1_148_037, 3_031_280)[j])
            self.assertEqual(read - request, (1_484_449, 3_153_275)[j])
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
        self.assertEqual(m["until"], 14_058_577_091)
        self.assertEqual(m["until"] - m["fresh"], 13_951_330_043)
        self.assertGreater(m["until"] + hold, PERF["writer_closed_ns"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], True)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (165_174_156, 122_421_204, 187_886_030, 13_873_751_247))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 80_043_980)
        self.assertEqual(offsets[-1] - end, 92_157_950)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [109_543_978, 108_978_310, 96_007_822, 95_799_688])
        # fanout brackets send() with two clock samples. The consumer may
        # observe the message before the sender takes its upper sample.
        # Keep the latter for all deadlines, even in this overlap case.
        self.assertEqual([r["resume_admitted_ns"] - (hold + finish)
                          for r, (_, finish) in zip(RANKS, writes, strict=True)],
                         [13_900_232, 13_363_593, 456_600, -86_748])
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
                         (115_544_985_600, 1_880_615, 473, 7))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 35)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 438)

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
        self.assertEqual([round(float(x), 6) for x in rates], [210.976365, 209.885832, 209.930355, 215.074457])
        self.assertAlmostEqual(float(sum(rates)), 845.867007554, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_813_302_489)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 788.650499943, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_246_509_087, 407_259_728))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 845.686135465, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 802.103553719, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 845.438424414, places=9)


if __name__ == "__main__":
    unittest.main()
