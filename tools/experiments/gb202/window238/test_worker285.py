# SPDX-License-Identifier: MIT
"""Recompute B54 from published offsets and local counts.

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


DATA = json.loads(Path(__file__).with_name("worker285-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker285(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 61_810_412)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 13_881_920)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 925_277)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 14_807_197)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 56_118_371)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 42_396_554)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 35)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_299_990_304)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1_249_632)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (1_257_916, 1_789_516)[j])
            self.assertEqual(read - request, (1_502_292, 1_849_864)[j])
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
        self.assertEqual(checked["rows"][-1], (158_827_762, 122_342_246, 188_022_887, None))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 80_377_080)
        self.assertEqual(offsets[-1] - end, 92_354_193)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [100_149_868, 107_348_060, 105_894_395, 108_210_248])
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
                         (117_692_497_920, 1_915_568, 432, 7))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 1)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 431)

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
        self.assertEqual([round(float(x), 6) for x in rates], [217.113168, 214.411009, 212.742976, 217.457838])
        self.assertAlmostEqual(float(sum(rates)), 861.724991043, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_588_412_068)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 805.667106594, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_242_947_149, 392_938_091))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 861.634933881, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 812.729283846, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 861.366675972, places=9)


if __name__ == "__main__":
    unittest.main()
