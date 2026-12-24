# SPDX-License-Identifier: MIT
"""Recompute B58 from published offsets and local counts.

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
    from .fence_cost import split
    from .frame_margins import frame_margins
else:
    from fence_cost import split
    from frame_margins import frame_margins


DATA = json.loads(Path(__file__).with_name("worker297-relative.json").read_bytes())
FENCES = json.loads(Path(__file__).with_name("fences297-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker297(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 61_678_588)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["status_before"] - boot["engine_start"], 17_610_612)
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 13_614_326)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 1_020_468)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 14_634_794)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 56_858_032)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 43_351_336)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 40)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_503_643_707)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1_794_955)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (1_805_507, 1_799_199)[j])
            self.assertEqual(read - request, (2_301_571, 2_716_491)[j])
            # Measure each rank independently. The difference between the
            # two maxima need not equal the longest stamp-to-read delay.
            self.assertEqual([r["read_ns"][j] - r["ack_ns"][j] for r in RANKS],
                             ([1_304_658, 787_344, 418_149, 496_064],
                              [574_728, 163_060, 205_260, 917_292])[j])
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
        self.assertEqual(m["until"], 14_082_412_282)
        self.assertEqual(m["until"] - m["fresh"], 13_936_578_453)
        self.assertGreater(m["until"] + hold, PERF["writer_closed_ns"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], True)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (127_028_491, 122_862_320, 188_695_896, 13_859_440_773))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 77_721_436)
        self.assertEqual(offsets[-1] - end, 89_025_540)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [96_948_940, 98_227_906, 97_260_564, 98_190_740])
        # fanout brackets send() with two clock samples. The consumer may
        # observe the message before the sender takes its upper sample.
        # All four admissions here occur after that upper sample.
        self.assertEqual([r["resume_admitted_ns"] - (hold + finish)
                          for r, (_, finish) in zip(RANKS, writes, strict=True)],
                         [4_260_231, 5_470_750, 4_459_292, 5_433_652])
        for r, (start, finish), row in zip(RANKS, writes, checked["rows"], strict=True):
            self.assertEqual(row, (350_000_000 - finish, m["fresh"] + 200_000_000 - finish,
                                   m["frame"] + 200_000_000 - finish, m["until"] - finish))
            self.assertGreater(min(row), 0)
            self.assertLessEqual(hold + start, r["resume_admitted_ns"])
            self.assertLessEqual(hold + finish, r["resume_done_ns"])
            self.assertLessEqual(r["resume_admitted_ns"], r["resume_done_ns"])
            self.assertLess(r["resume_done_ns"], r["final_done_ns"])

    def test_fast291_and_fence288(self):
        self.assertEqual((FENCES["clock"], FENCES["origin"], FENCES["unit"]),
                         ("perf_counter_ns", "first frame", "ns"))
        self.assertEqual(FENCES["until_ns"], DATA["margins_input"]["until"] + PERF["last_hold_frame_ns"])
        self.assertEqual(FENCES["fast291"], [[1, True], [2, True]])
        expected = [(92_094_744, 13_629_678, 247_300_240), (91_641_387, 13_759_090, 245_927_856)]
        previous = 0
        for i, (row, signal, times) in enumerate(zip(FENCES["fences"], PERF["request_in_ns"],
                                                     expected, strict=True)):
            marks = row["marks"]
            self.assertIs(FENCES["fast291"][i][1], True)
            self.assertEqual((row["client"], marks["epoch"], marks["loops"]), (i+1, i+1, 3))
            self.assertLess(previous, marks["pause"][0])
            self.assertLessEqual(marks["pause"][5], signal)
            self.assertLessEqual(max(r["read_ns"][i] for r in RANKS), marks["pause"][6])
            self.assertEqual(marks["still"][-1], row["handoff_ns"])
            result = split(tuple(marks["pause"]), tuple(marks["still"]))
            p, s = result["pause"], result["still"]
            parts = row["parts_ns"]
            self.assertEqual(parts, dict(lock=result["lock"], witness=p[1]+p[3]+s[1]+s[3],
                                         ready=result["ready"] + marks["ready_ns"], bridge=p[5],
                                         progress=p[6] - marks["ready_ns"], pause_audit=p[7],
                                         fenced=p[8], between=result["between"], still_audit=s[4], group=s[6]))
            self.assertGreaterEqual(min(parts.values()), 0)
            self.assertEqual(sum(parts.values()), result["elapsed"])
            self.assertEqual((parts["pause_audit"], parts["still_audit"], result["elapsed"]), times)
            previous = row["handoff_ns"]
        self.assertLess(previous, PERF["request_end_ns"])

    def test_service_return(self):
        service = FENCES["service"]
        events = service["from_cut_boottime_ns"]
        ordered = [events[k] for k in ("armed", "guard-ready", "drained", "baseline",
                                       "access", "restored", "guard-post")]
        self.assertEqual(ordered, sorted(ordered))
        self.assertLess(events["guard-ready"], 0)
        self.assertEqual(events["drained"], service["drain"]["drain_from_cut_ns"])
        self.assertEqual(events["access"], 82_046_690_380)
        self.assertEqual(events["restored"], 101_906_004_652)
        for key in ("armed_before_cut", "protections", "retired", "return_ok"):
            self.assertIs(service[key], True)
        self.assertEqual(service["notice_http"], [503, 401])
        for key in ("access_http", "verifier_http"):
            self.assertEqual(service[key], [200, 200, 401])
        self.assertEqual((service["C_ready"], service["stock_contexts"], service["stock_management"],
                          service["guard_post"]), ("ready", 4, "running", "observed"))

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
                         (116_573_122_560, 1_897_349, 443, 7))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 0)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 443)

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
        self.assertEqual([round(float(x), 6) for x in rates], [213.895190, 210.312835, 211.246479, 217.433966])
        self.assertAlmostEqual(float(sum(rates)), 852.888470818, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_772_479_014)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 796.091126217, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_272_906_066, 395_016_517))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 852.925116526, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 828.921209968, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 852.792812711, places=9)

    def test_change_from_b57(self):
        # Observed differences between runs, not an isolated treatment effect.
        old = json.loads(Path(__file__).with_name("worker294-relative.json").read_bytes())
        prior = json.loads(Path(__file__).with_name("fences294-relative.json").read_bytes())

        def rates(data):
            counts = data["counts"]
            perf = data["perf_from_first_frame"]
            scale = counts["tile_rows"] * counts["tile_cols"] * counts["K"]
            active = sum(Fraction(r["classified_tiles"] * scale, r["active_ns"] * 1000)
                         for r in perf["ranks"])
            elapsed = Fraction(counts["classified_tiles"] * scale, perf["writer_closed_ns"] * 1000)
            return active, elapsed

        active, elapsed = rates(DATA)
        prev_active, prev_elapsed = rates(old)
        self.assertAlmostEqual(float(active - prev_active), -4.052948151, places=9)
        self.assertAlmostEqual(float(elapsed - prev_elapsed), -6.772789597, places=9)
        for i, (now, before) in enumerate(zip(FENCES["fences"], prior["fences"], strict=True)):
            dt = {k: v - before["parts_ns"][k] for k, v in now["parts_ns"].items()}
            self.assertEqual(dt["pause_audit"], (-77_122, 5_357_994)[i])
            self.assertEqual(dt["still_audit"], (155_714, 1_125_886)[i])
            self.assertEqual(sum(dt.values()), (2_197_747, 3_132_955)[i])


if __name__ == "__main__":
    unittest.main()
