# SPDX-License-Identifier: MIT
"""Recompute B59 from published offsets and local counts.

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


DATA = json.loads(Path(__file__).with_name("worker301-relative.json").read_bytes())
FENCES = json.loads(Path(__file__).with_name("fences301-relative.json").read_bytes())
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class Worker301(unittest.TestCase):
    def test_fresh88(self):
        boot = DATA["boottime_from_fresh_begin_ns"]
        self.assertEqual(boot["begin"], 0)
        self.assertEqual(boot["end"], 62_492_800)
        for branch in [("isolation_start", "isolation_listed", "isolation_end"),
                       ("engine_start", "status_before", "metrics", "status_after")]:
            marks = [boot[k] for k in ("begin", "protected", "settled", "marker", *branch,
                                       "joined", "settled_after", "marker_after", "end")]
            self.assertEqual(marks, sorted(marks))
        self.assertLess(boot["engine_start"], boot["isolation_listed"])
        self.assertEqual(boot["status_before"] - boot["engine_start"], 17_068_117)
        self.assertEqual(boot["isolation_listed"] - boot["isolation_start"], 14_845_585)
        self.assertEqual(boot["isolation_end"] - boot["isolation_listed"], 969_702)
        self.assertEqual(boot["isolation_end"] - boot["isolation_start"], 15_815_287)
        self.assertEqual(boot["status_after"] - boot["engine_start"], 57_620_893)
        self.assertEqual(boot["status_after"] - boot["isolation_end"], 42_901_633)

    def test_two_requests_one_hold(self):
        self.assertEqual([r["rank"] for r in RANKS], list(range(4)))
        self.assertEqual(COUNTS["zero_frames"], 39)
        first, second = PERF["request_in_ns"]
        self.assertLess(first, second)
        self.assertEqual(PERF["request_end_ns"] - first, 2_425_351_256)
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1_267_797)
        for j, request in enumerate((first, second)):
            ack = max(r["ack_ns"][j] for r in RANKS)
            read = max(r["read_ns"][j] for r in RANKS)
            self.assertEqual(ack - request, (1_273_542, 2_924_370)[j])
            self.assertEqual(read - request, (1_504_033, 3_010_454)[j])
            # Measure each rank independently. The difference between the
            # two maxima need not equal the longest stamp-to-read delay.
            self.assertEqual([r["read_ns"][j] - r["ack_ns"][j] for r in RANKS],
                             ([230_491, 146_757, 132_743, 102_446],
                              [109_560, 86_662, 68_840, 79_996])[j])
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
        self.assertEqual(m["until"], 14_298_284_783)
        self.assertEqual(m["until"] - m["fresh"], 14_156_619_740)
        self.assertGreater(m["until"] + hold, PERF["writer_closed_ns"])
        writes = tuple(map(tuple, m["writes"]))
        checked = frame_margins(m["hold"], m["fresh"], m["frame"], m["until"], writes)
        self.assertIs(checked["until_known"], True)
        self.assertEqual(checked["missing"], 0)
        self.assertEqual(checked["limiting_known"], (1,))
        self.assertIsNone(checked["first_late"])
        self.assertEqual(checked["rows"][-1], (130_127_533, 121_792_576, 188_304_993, 14_078_412_316))
        offsets = [hold + stamp for row in writes for stamp in row]
        self.assertEqual(offsets[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, resume["begin"], resume["fresh_begin"], resume["fresh_end"],
                 resume["ready"], resume["check1"], resume["extend"], resume["check2"],
                 resume["send"], *offsets, resume["end"]]
        self.assertEqual(marks, sorted(marks))
        self.assertEqual(resume["check1"] - end, 81_889_148)
        self.assertEqual(offsets[-1] - end, 93_584_155)
        self.assertEqual([r["resume_done_ns"] - end for r in RANKS],
                         [100_976_382, 101_840_340, 102_479_755, 100_389_815])
        # fanout brackets send() with two clock samples. The consumer may
        # observe the message before the sender takes its upper sample.
        # All four admissions here occur after that upper sample.
        self.assertEqual([r["resume_admitted_ns"] - (hold + finish)
                          for r, (_, finish) in zip(RANKS, writes, strict=True)],
                         [3_750_271, 4_568_209, 5_153_638, 3_112_314])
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
        self.assertEqual([row["epoch"] for row in FENCES["poll301"]], [1, 2])
        expected = [(84_176_914, 13_899_152, 248_552_204), (93_732_727, 14_334_332, 244_813_622)]
        previous = 0
        for i, (row, signal, times) in enumerate(zip(FENCES["fences"], PERF["request_in_ns"],
                                                     expected, strict=True)):
            marks = row["marks"]
            self.assertIs(FENCES["fast291"][i][1], True)
            self.assertEqual((row["body_order"], row["client"], marks["epoch"], marks["loops"]),
                             (i+1, 2-i, i+1, (5, 4)[i]))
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

    def test_join_by_interim_and_body_order(self):
        # The before-body filenames and epochs are ordinal, unlike the client index.
        clients = json.loads(Path(__file__).with_name("clients301-relative.json").read_bytes())["B59"]["clients"]
        ordered = sorted(clients, key=lambda x: x["marks_ns"]["body"])
        pairs = list(zip(FENCES["fences"], ordered, strict=True))
        for order, (fence, client) in enumerate(pairs, 1):
            self.assertEqual((fence["body_order"], fence["client"]), (order, client["index"]))
            w, m = client["worker_marks_ns"], client["marks_ns"]
            self.assertLess(m["interim"], w["bridge_start"])
            self.assertLess(m["before_body_record"], w["handoff"])
            self.assertLess(w["handoff"], m["body"])
        # Compare intervals within each clock. Never subtract timestamps across clocks.
        (first, c1), (second, c2) = pairs
        self.assertEqual(second["handoff_ns"] - first["handoff_ns"], 250_552_558)
        self.assertEqual(c2["worker_marks_ns"]["handoff"] - c1["worker_marks_ns"]["handoff"], 250_554_940)

    def test_poll_totals(self):
        loops, ready, wait, visits, parsed, read, parse_ns, read_ns, sleep_ns = (0,) * 9
        for row, counters in zip(FENCES["fences"], FENCES["poll301"], strict=True):
            marks = row["marks"]
            loops += marks["loops"]
            ready += marks["ready_ns"]
            wait += marks["pause"][7] - marks["pause"][6]
            visits += counters["read"][0]
            read += counters["read"][2]
            parsed += counters["parse"][2]
            parse_ns += counters["parse"][1]
            read_ns += counters["read"][1]
            sleep_ns += counters["sleep"][1]
        self.assertEqual((loops, visits, parsed, read), (9, 17, 473_994, 1_006_559))
        self.assertEqual((wait, ready, read_ns, parse_ns, sleep_ns),
                         (121_285_754, 33_872_733, 5_589_130, 42_193_185, 36_322_257))
        self.assertEqual(wait - ready - read_ns - parse_ns - sleep_ns, 3_308_449)

    def test_service_return(self):
        service = FENCES["service"]
        events = service["from_cut_boottime_ns"]
        ordered = [events[k] for k in ("armed", "guard-ready", "drained", "baseline",
                                       "access", "restored", "guard-post")]
        self.assertEqual(ordered, sorted(ordered))
        self.assertLess(events["guard-ready"], 0)
        self.assertEqual(events["drained"], service["drain"]["drain_from_cut_ns"])
        self.assertEqual(events["access"], 86_581_589_743)
        self.assertEqual(events["restored"], 106_581_087_319)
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
                         (116_362_629_120, 1_893_923, 477, 6))
        self.assertEqual(sum(r["ledger"]["tail_cancelled_excluded"] for r in RANKS), 57)
        self.assertEqual(sum(r["ledger"]["folded_cancelled"] for r in RANKS), 420)
        self.assertEqual([r["ledger"]["tail_misses"] for r in RANKS], [0, 0, 0, 7])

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
        self.assertEqual([round(float(x), 6) for x in rates], [214.347145, 209.276169, 212.418159, 217.518485])
        self.assertAlmostEqual(float(sum(rates)), 853.559958211, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76_622_731_260)
        total = COUNTS["classified_tiles"] * scale
        self.assertAlmostEqual(total / (elapsed * 1_000), 796.206675132, places=9)
        # Shared envelopes include skew at the four workers' start and finish.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        self.assertEqual((before, after), (71_153_160_137, 346_341_513))
        held = sum(r["hold_tiles"] for r in RANKS) * scale
        self.assertAlmostEqual(held / (before * 1_000), 853.392169536, places=9)
        self.assertAlmostEqual((total - held) / (after * 1_000), 825.717930626, places=9)
        self.assertAlmostEqual(total / ((before + after) * 1_000), 853.258116325, places=9)

    def test_change_from_b57_and_b58(self):
        # Observed differences between runs, not an isolated treatment effect.

        def rates(data):
            counts = data["counts"]
            perf = data["perf_from_first_frame"]
            scale = counts["tile_rows"] * counts["tile_cols"] * counts["K"]
            active = sum(Fraction(r["classified_tiles"] * scale, r["active_ns"] * 1000)
                         for r in perf["ranks"])
            elapsed = Fraction(counts["classified_tiles"] * scale, perf["writer_closed_ns"] * 1000)
            return active, elapsed

        active, elapsed = rates(DATA)
        comparisons = [
            ("294", -3.381460758, -6.657240682, [(-7_994_952, 425_188, 3_449_711),
                                                   (7_449_334, 1_701_128, 2_018_721)]),
            ("297", 0.671487393, 0.115548915, [(-7_917_830, 269_474, 1_251_964),
                                                (2_091_340, 575_242, -1_114_234)]),
        ]
        for number, active_delta, elapsed_delta, deltas in comparisons:
            with self.subTest(reference=number):
                old = json.loads(Path(__file__).with_name(f"worker{number}-relative.json").read_bytes())
                prior = json.loads(Path(__file__).with_name(f"fences{number}-relative.json").read_bytes())
                prev_active, prev_elapsed = rates(old)
                self.assertAlmostEqual(float(active - prev_active), active_delta, places=9)
                self.assertAlmostEqual(float(elapsed - prev_elapsed), elapsed_delta, places=9)
                for now, before, expected in zip(FENCES["fences"], prior["fences"], deltas, strict=True):
                    dt = {k: v - before["parts_ns"][k] for k, v in now["parts_ns"].items()}
                    self.assertEqual((dt["pause_audit"], dt["still_audit"], sum(dt.values())), expected)


if __name__ == "__main__":
    unittest.main()
