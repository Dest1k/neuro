# SPDX-License-Identifier: MIT
"""Reconcile B63 body permissions, POLL301, delivery and service return.

Worker offsets use perf_counter_ns from the first frame. Service and client
offsets use CLOCK_BOOTTIME from the cut and first client start respectively.
Join the two clocks by body order and client identity only.
"""
from collections import Counter
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.fence288 import breakdown
from tools.experiments.gb202.window238.visits import visits


def data(name):
    return json.loads(Path(__file__).with_name(name + "-relative.json").read_bytes())


REPORT = data("fences318")
FENCES = REPORT["fences"]
SERVICE = REPORT["service"]
WORKER = data("worker318")
PERF = WORKER["perf_from_first_frame"]


class Fences318(unittest.TestCase):
    def test_fast291_and_disjoint_stages(self):
        self.assertEqual((REPORT["clock"], REPORT["origin"], REPORT["unit"]),
                         ("perf_counter_ns", "first frame", "ns"))
        self.assertEqual(REPORT["until_ns"], PERF["last_hold_frame_ns"] + WORKER["margins_input"]["until"])
        self.assertEqual(REPORT["fast291"], [[1, True], [2, True]])
        expected = [(1, 2, 6, 89_958_344, 13_394_643, 262_715_532),
                    (2, 1, 4, 90_295_474, 13_656_688, 239_365_932)]
        for row, fast, result in zip(FENCES, REPORT["fast291"], expected, strict=True):
            marks = row["marks"]
            parts = breakdown(marks, row["handoff_ns"])
            self.assertEqual(parts, row["parts_ns"])
            self.assertIs(fast[1], True)
            self.assertEqual(fast[0], marks["epoch"])
            self.assertEqual(marks["epoch"], row["body_order"])
            self.assertEqual((marks["epoch"], row["client"], marks["loops"], parts["pause_audit"],
                              parts["still_audit"], sum(parts.values())), result)
        first, second = FENCES
        self.assertEqual(second["marks"]["pause"][0] - first["handoff_ns"], 6_840_828)
        self.assertEqual(second["handoff_ns"] - first["marks"]["pause"][0], 508_922_292)

    def test_both_bridges_observe_the_same_hold(self):
        ranks = PERF["ranks"]
        self.assertEqual([r["rank"] for r in ranks], list(range(4)))
        for i, (row, signal) in enumerate(zip(FENCES, PERF["request_in_ns"], strict=True)):
            pause = row["marks"]["pause"]
            self.assertEqual(row["tiles_by_rank"], [r["hold_tiles"] for r in ranks])
            self.assertEqual(row["done_ns_by_rank"], [r["hold_done_ns"] for r in ranks])
            self.assertLessEqual(pause[5], signal)
            for rank in ranks:
                ack, read = rank["ack_ns"][i], rank["read_ns"][i]
                self.assertLessEqual(max(signal, rank["hold_done_ns"]), ack)
                self.assertLessEqual(ack, read)
                self.assertLessEqual(read, row["bridge_confirmed_ns"])
            self.assertLessEqual(row["bridge_confirmed_ns"], pause[6])
            self.assertEqual(max(r["ack_ns"][i] for r in ranks) - signal, (2_049_132, 1_990_288)[i])
            self.assertEqual(max(r["read_ns"][i] for r in ranks) - signal, (2_124_708, 2_071_216)[i])
        first, second = FENCES
        end = PERF["request_end_ns"]
        order = [second["handoff_ns"], first["delivered_ns"], second["delivered_ns"],
                 PERF["last_hold_frame_ns"], end, PERF["resume265_ns"]["fresh_begin"],
                 PERF["resume_frame_end_ns"], min(r["resume_admitted_ns"] for r in ranks)]
        self.assertEqual(order, sorted(order))
        self.assertEqual(max(r["resume_done_ns"] for r in ranks) - end, 101_445_016)

    def test_poll301(self):
        totals = Counter()
        expected = [(69_153_716, 1_809_283, 295_365), (63_432_242, 1_631_001, 178_188)]
        for row, poll, result in zip(FENCES, REPORT["poll301"], expected, strict=True):
            marks = row["marks"]
            self.assertEqual(marks["epoch"], poll["epoch"])
            total = marks["pause"][7] - marks["pause"][6]
            ready, loops = marks["ready_ns"], marks["loops"]
            read, parse, sleep = (tuple(poll[name]) for name in ("read", "parse", "sleep"))
            residual, excluded, low, high = visits(total, ready, loops, read, parse, sleep)
            self.assertEqual((low, high), (0, 0))
            # Four visits on success leave exactly one visit per failed pass.
            self.assertEqual(read[0] - 4, loops - 1)
            self.assertEqual(read[1] + parse[1] + sleep[1] + residual, row["parts_ns"]["progress"])
            self.assertEqual((total, residual, excluded), result)
            totals.update(total=total, ready=ready, loops=loops, calls=read[0], sleeps=sleep[0],
                          read=read[1], parse=parse[1], sleep=sleep[1], other=residual,
                          read_bytes=read[2], parsed_bytes=parse[2])
        self.assertEqual(totals, dict(total=132_585_958, ready=42_031_718, loops=10, calls=16, sleeps=8,
                                      read=2_946_754, parse=42_879_065, sleep=41_288_137, other=3_440_284,
                                      read_bytes=947_613, parsed_bytes=474_060))

    def test_change_from_b59(self):
        # Both observations have the same body order. Polling is nested inside the fences.
        prior = data("fences301")["fences"]
        for rows in (FENCES, prior):
            self.assertEqual([r["client"] for r in rows], [2, 1])

        def intervals(rows):
            pauses = [r["marks"]["pause"] for r in rows]
            return (sum(r["handoff_ns"] - p[0] for r, p in zip(rows, pauses, strict=True)),
                    sum(p[7] - p[6] for p in pauses), sum(r["marks"]["ready_ns"] for r in rows))

        changes = [a - b for a, b in zip(intervals(FENCES), intervals(prior), strict=True)]
        self.assertEqual(changes, [8_715_638, 11_300_204, 8_158_985])

    def test_client_order_and_delivery_boottime(self):
        clients = data("clients318")
        self.assertEqual((clients["clock"], clients["origin"]),
                         ("CLOCK_BOOTTIME", "earliest client start per leg"))
        start = SERVICE["first_client_from_cut_ns"]
        events = SERVICE["from_cut_boottime_ns"]
        leg = clients["B63"]
        ordered = sorted(leg["clients"], key=lambda c: c["marks_ns"]["body"])
        spans = leg["delivery_spans_ns"]
        for row, client, delivery in zip(FENCES, ordered, ("first_delivery", "delivered"), strict=True):
            self.assertEqual(row["client"], client["index"])
            marks, worker = client["marks_ns"], client["worker_marks_ns"]
            record = events[f"before-body-{row['body_order']}"] - start
            self.assertEqual(marks["before_body_record"], record)
            order = [marks["interim"], worker["bridge_start"], worker["bridge_confirmed"],
                     marks["before_body_snapshot"], record, worker["handoff"], marks["body"],
                     marks["finish"], events[f"client-{row['client']}-exited"] - start, *spans[delivery]]
            self.assertEqual(order, sorted(order))
        before, after = spans["final_read"]
        self.assertLessEqual(before, leg["settled_row_ns"])
        self.assertLessEqual(leg["settled_row_ns"], after)
        self.assertLess(after, events["settled"] - start)

    def test_service_return(self):
        events = SERVICE["from_cut_boottime_ns"]
        keys = ("armed", "guard-ready", "notice", "drained", "baseline", "wstart", "wactive", "whold",
                "before-body-1", "before-body-2", "client-2-exited", "client-1-exited", "settled",
                "wresume", "wstop", "released", "access", "restored", "guard-post")
        order = [events[k] for k in keys]
        self.assertEqual(order, sorted(order))
        self.assertLess(events["guard-ready"], 0)
        self.assertGreater(events["notice"], 0)
        self.assertLess(events["guard-post"], SERVICE["guard_due_from_cut_ns"])
        self.assertEqual(events["drained"], SERVICE["drain"]["drain_from_cut_ns"])
        for key in ("active_at_cut", "pending_at_cut", "active_drained", "pending_drained", "unknown_growth"):
            self.assertEqual(SERVICE["drain"][key], 0)
        self.assertEqual((events["access"], events["restored"]), (81_595_340_635, 101_903_403_995))
        self.assertEqual((SERVICE["delivery"], SERVICE["confirmed_exits"]), (2, 2))
        self.assertIs(SERVICE["delivery_unknown"], False)
        for key in ("armed_before_cut", "protections", "retired", "return_ok", "slot_released"):
            self.assertIs(SERVICE[key], True)
        self.assertEqual(SERVICE["notice_http"], [503, 401])
        for key in ("access_http", "verifier_http"):
            self.assertEqual(SERVICE[key], [200, 200, 401])
        self.assertEqual((SERVICE["C_ready"], SERVICE["stock_contexts"], SERVICE["stock_management"],
                          SERVICE["guard_post"]), ("ready", 4, "running", "observed"))
        self.assertEqual((SERVICE["removed"], SERVICE["remaining"]), (61, 0))


if __name__ == "__main__":
    unittest.main()
