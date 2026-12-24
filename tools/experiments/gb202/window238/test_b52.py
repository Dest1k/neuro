# SPDX-License-Identifier: MIT
"""Recompute the B52 measurements solely from the public relative counters.

The client and gateway use CLOCK_BOOTTIME relative to the first client start.
The publisher and workers use perf_counter_ns relative to the first frame.
margins_input has a separate zero at the last HOLD frame. No absolute origin,
cross-clock subtraction or reconstruction of the unobserved until deadline.
"""
from fractions import Fraction
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("b52-relative.json").read_text())
BOOT = DATA["boottime_from_first_client"]
PERF = DATA["perf_from_first_frame"]
RANKS = PERF["ranks"]
COUNTS = DATA["counts"]


class B52(unittest.TestCase):
    def test_clients(self):
        self.assertEqual([COUNTS[k] for k in ("model_requests", "confirmed_exits", "delivery")], [2]*3)
        clients = BOOT["clients"]
        self.assertEqual([c["index"] for c in clients], [1, 2])
        for c, expected in zip(clients, ((1142240432, 852768610, 1816643789, 551274531),
                                         (1705997323, 1121602075, 1539790660, 19502373))):
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual([c[k] for k in ("prompt_tokens", "cached_tokens", "completion_tokens")],
                             [371, 256, 192])
            self.assertEqual((len(chunks), chunks[0], chunks[-1]), (33, m["content_first"], m["content_last"]))
            order = [m[k] for k in ("start", "headers_sent", "interim", "body", "sent", "headers")]
            order += [c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertEqual(order, sorted(order))
            # The first usage counter is zero. Each subsequent counter is
            # aligned with one content portion, not one individual token.
            self.assertEqual(c["usage_cumulative"], [0, *range(1, 192, 6), 192])
            self.assertEqual(len(c["usage_cumulative"]), len(chunks) + 1)
            self.assertEqual((chunks[0] - m["start"], chunks[0] - m["body"],
                              m["eof"] - m["body"], max(b-a for a, b in zip(chunks, chunks[1:]))), expected)
        marks = [c["marks_ns"] for c in clients]
        self.assertEqual(min(m["start"] for m in marks), 0)
        self.assertEqual(min(m["content_last"] for m in marks) - max(m["content_first"] for m in marks),
                         394098449)
        self.assertEqual(min(m["eof"] for m in marks) - max(m["body"] for m in marks), 1520553735)
        self.assertEqual(BOOT["settled_row_ns"] - max(m["finish"] for m in marks), 205830062)

    def test_separate_delivery_and_resume_checks(self):
        spans = BOOT["delivery_spans_ns"]
        d = BOOT["delivery_isolation_ns"]
        lo, hi = spans["firewall"]
        ordered = [spans["parallel"][0], lo, d["isolation_start"], d["isolation_listed"],
                   d["isolation_end"], hi, spans["parallel"][1],
                   spans["final_read"][0], BOOT["settled_row_ns"], spans["final_read"][1]]
        self.assertEqual(ordered, sorted(ordered))
        self.assertEqual(spans["parallel"][1] - spans["parallel"][0], 178083505)
        self.assertEqual(hi - lo, 176761035)
        self.assertEqual(d["isolation_listed"] - d["isolation_start"], 172253783)
        self.assertEqual(d["isolation_end"] - d["isolation_listed"], 1022316)
        f = BOOT["fresh88_ns"]
        self.assertGreater(f["begin"], spans["final_read"][1])
        self.assertEqual(f["isolation_listed"] - f["isolation_start"], 13965091)
        self.assertEqual(f["isolation_end"] - f["isolation_listed"], 935218)
        self.assertEqual(f["isolation_end"] - f["isolation_start"], 14900309)
        self.assertEqual(f["status_after"] - f["engine_start"], 57567515)
        self.assertEqual(f["status_after"] - f["isolation_end"], 43785224)
        self.assertLess(f["engine_start"], f["isolation_end"])
        self.assertLessEqual(max(f["isolation_end"], f["status_after"]), f["joined"])
        # End is the last archived mark before the separate strict time check.
        self.assertEqual(f["end"] - f["begin"], 62601751)

    def test_hold_and_first_positive_frame(self):
        self.assertEqual([rank["rank"] for rank in RANKS], list(range(4)))
        first, second = PERF["request_in_ns"]
        self.assertEqual(max(r["hold_done_ns"] for r in RANKS) - first, 1511267)
        for i, request in enumerate((first, second)):
            self.assertEqual(max(r["ack_ns"][i] for r in RANKS) - request, (1520426, 2784466)[i])
            self.assertEqual(max(r["read_ns"][i] for r in RANKS) - request, (1740664, 3323632)[i])
        end, r = PERF["request_end_ns"], PERF["resume265_ns"]
        self.assertEqual(end - first, 2413549695)
        self.assertEqual(r["check1"] - end, 80341773)
        self.assertEqual(PERF["resume_frame_end_ns"] - end, 92680782)
        self.assertEqual([rank["resume_done_ns"] - end for rank in RANKS],
                         [101171177, 100372108, 98279464, 98938460])
        m, hold = DATA["margins_input"], PERF["last_hold_frame_ns"]
        self.assertEqual(m["hold"], 0)
        self.assertIsNone(m["until"])
        self.assertEqual(m["fresh"] + hold, r["fresh_begin"])
        self.assertEqual(m["frame"] + hold, r["check1"])
        self.assertEqual(len(m["writes"]), 4)
        writes = [stamp + hold for row in m["writes"] for stamp in row]
        self.assertEqual(writes[-1], PERF["resume_frame_end_ns"])
        marks = [hold, end, r["begin"], r["fresh_begin"], r["fresh_end"], r["ready"],
                 r["check1"], r["extend"], r["check2"], r["send"], *writes, r["end"]]
        self.assertEqual(marks, sorted(marks))
        for rank, (_, finish) in zip(RANKS, m["writes"]):
            self.assertLessEqual(hold + finish, rank["resume_admitted_ns"])
            self.assertLessEqual(rank["resume_admitted_ns"], rank["resume_done_ns"])

    def test_work_and_rates(self):
        # Local ledger counts only. There is no pool acceptance measurement.
        for k in ("classified_tiles", "classified_completions", "classified_cancelled", "local_receipts_verified"):
            self.assertEqual(sum(r[k] for r in RANKS), COUNTS[k])
        self.assertEqual((COUNTS["classified_tiles"], COUNTS["classified_completions"],
                          COUNTS["classified_cancelled"], COUNTS["local_receipts_verified"]),
                         (116821340160, 1901389, 499, 7))
        tile = COUNTS["tile_rows"] * COUNTS["tile_cols"]
        per_tile = tile * COUNTS["K"]
        self.assertEqual(per_tile, 524288)
        rates = []
        for r in RANKS:
            self.assertEqual(r["classified_tiles"] * tile,
                             r["classified_completions"] * COUNTS["rows"] * COUNTS["cols"])
            active = ((r["hold_done_ns"] - r["first_admitted_ns"])
                      + (r["final_done_ns"] - r["resume_admitted_ns"]))
            self.assertEqual(active, r["active_ns"])
            rates.append(Fraction(r["classified_tiles"] * per_tile, active * 1000))
        self.assertEqual([round(float(x), 6) for x in rates], [209.858443, 209.730951, 210.951008, 225.385340])
        self.assertAlmostEqual(float(sum(rates)), 855.925741572, places=9)
        elapsed = PERF["writer_closed_ns"] - PERF["first_frame_ns"]
        self.assertEqual(elapsed, 76544811076)
        self.assertAlmostEqual(COUNTS["classified_tiles"] * per_tile / (elapsed * 1000), 800.159095422, places=9)
        # Shared envelopes include skew across ranks. Their ratio differs
        # from the sum of rates with a separate active duration per rank.
        before = max(r["hold_done_ns"] for r in RANKS) - min(r["first_admitted_ns"] for r in RANKS)
        after = max(r["final_done_ns"] for r in RANKS) - min(r["resume_admitted_ns"] for r in RANKS)
        held = sum(r["hold_tiles"] for r in RANKS)
        self.assertEqual((before, after), (71195709015, 387485120))
        self.assertAlmostEqual(held * per_tile / (before * 1000), 855.746141361, places=9)
        self.assertAlmostEqual((COUNTS["classified_tiles"] - held) * per_tile / (after * 1000),
                               832.479757587, places=9)
        self.assertAlmostEqual(COUNTS["classified_tiles"] * per_tile / ((before+after) * 1000),
                               855.620198706, places=9)


if __name__ == "__main__":
    unittest.main()
