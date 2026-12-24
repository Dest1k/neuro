# SPDX-License-Identifier: MIT
"""Recompute the paired client times from relative CLOCK_BOOTTIME observations.

Each leg has its own zero. Portion times mark grouped SSE content. Usage starts
with a zero count followed by one cumulative count per observed portion.
"""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("clients283-relative.json").read_bytes())
B, A = DATA["B53"], DATA["A44"]


class PairedClients(unittest.TestCase):
    def test_streams_by_client_index(self):
        # Start to first content, body to first content, before-body record
        # to body, and longest observed gap between portions, in nanoseconds.
        expected = (
            (1798048120, 1159987200, 89740940, 20016348),
            (1230365284, 896895915, 84034649, 549565346),
            (996102083, 804259084, 1768528, 473641236),
            (1488013752, 1110867536, 2835974, 17468872),
        )
        self.assertEqual(DATA["clock"], "CLOCK_BOOTTIME")
        for leg in (B, A):
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
        for c, values in zip(B["clients"] + A["clients"], expected):
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            self.assertEqual((len(chunks), chunks[0], chunks[-1]),
                             (33, m["content_first"], m["content_last"]))
            order = [m[k] for k in ("start", "headers_sent", "interim", "before_body_snapshot",
                                    "before_body_record", "body", "sent", "headers")]
            order += [c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(0 <= a < b for a, b in zip(order, order[1:])))
            self.assertEqual(len(c["usage_cumulative"]), len(chunks) + 1)
            self.assertEqual(c["usage_cumulative"], [0, *range(1, 192, 6), 192])
            self.assertEqual(c["max_gap_ns"], max(b-a for a, b in zip(chunks, chunks[1:])))
            self.assertEqual((chunks[0]-m["start"], chunks[0]-m["body"],
                              m["body"]-m["before_body_record"], c["max_gap_ns"]), values)

    def test_pair_by_body_order(self):
        for leg, order, overlap in ((B, [2, 1], (1563974139, 388329914)),
                                    (A, [1, 2], (1480694728, 365573468))):
            self.assertEqual(leg["body_order"], order)
            clients = sorted(leg["clients"], key=lambda c: c["marks_ns"]["body"])
            self.assertEqual([c["index"] for c in clients], order)
            first, second = [c["marks_ns"] for c in clients]
            self.assertEqual(first["start"], 0)
            for key in ("start", "body", "content_first", "content_last", "eof", "finish"):
                self.assertLess(first[key], second[key])
            chunks = clients[0]["chunk_ns"]
            self.assertEqual(chunks[2]-chunks[1], clients[0]["max_gap_ns"])
            actual = first["eof"]-second["body"], first["content_last"]-second["content_first"]
            self.assertEqual(actual, overlap)
            self.assertEqual(leg["overlap_ns"], dict(body_to_eof=actual[0], content=actual[1]))

            # The second sender finished last in both observed legs.
            # These disjoint intervals cover the full two-client span.
            phases = dict(to_first_body=first["body"],
                          between_bodies=second["body"]-first["body"],
                          second_body_to_first_content=second["content_first"]-second["body"],
                          second_first_to_last_content=second["content_last"]-second["content_first"],
                          second_last_content_to_finish=second["finish"]-second["content_last"])
            self.assertEqual(leg["phases_ns"], phases)
            self.assertEqual(sum(phases.values()), second["finish"])
            self.assertEqual(leg["elapsed_ns"], second["finish"])

    def test_elapsed_difference(self):
        self.assertEqual((B["elapsed_ns"], A["elapsed_ns"]), (2212063243, 1879487403))
        diff = {k: v - A["phases_ns"][k] for k, v in B["phases_ns"].items()}
        self.assertEqual(diff, DATA["B53_minus_A44_ns"])
        self.assertEqual(diff, dict(to_first_body=141626370, between_bodies=118244331,
                                    second_body_to_first_content=49119664,
                                    second_first_to_last_content=23242754,
                                    second_last_content_to_finish=342721))
        self.assertEqual(diff["to_first_body"] + diff["between_bodies"], 259870701)
        self.assertEqual(sum(diff.values()), B["elapsed_ns"]-A["elapsed_ns"])
        self.assertEqual(sum(diff.values()), 332575840)

    def test_handoff_in_body_order(self):
        # The before-body record is stamped before the write is synced. The
        # span includes additional checks before the final worker handoff.
        for index, expected in ((2, (83891462, 143187)), (1, (89577044, 163896))):
            client = B["clients"][index-1]
            m, w = client["marks_ns"], client["worker_marks_ns"]
            self.assertTrue(m["interim"] < w["bridge_start"] < w["bridge_confirmed"]
                            < m["before_body_snapshot"] < m["before_body_record"]
                            < w["handoff"] < m["body"])
            self.assertEqual((w["handoff"]-m["before_body_record"], m["body"]-w["handoff"]),
                             expected)
        for client in A["clients"]:
            self.assertNotIn("worker_marks_ns", client)

    def test_settled_outside_client_span(self):
        for leg, expected in (
                (B, (206820040, 175642418, 174712043, 169979258, 1011173)),
                (A, (197956702, 178598868, 177296888, 170638884, 963928))):
            spans, cost = leg["delivery_spans_ns"], leg["delivery_isolation_ns"]
            start, end = spans["parallel"]
            lo, hi = spans["firewall"]
            for key in ("status_before", "metrics", "status_after", "timer", "verifier"):
                left, right = spans[key]
                self.assertTrue(start < left < right < hi < end)
            marks = [leg["elapsed_ns"], *spans["delivered"], *spans["wait"], start, lo,
                     cost["isolation_start"], cost["isolation_listed"], cost["isolation_end"],
                     hi, end, spans["final_read"][0], leg["settled_row_ns"], spans["final_read"][1]]
            self.assertEqual(marks, sorted(marks))
            self.assertEqual((leg["settled_row_ns"]-leg["elapsed_ns"], end-start, hi-lo,
                              cost["isolation_listed"]-cost["isolation_start"],
                              cost["isolation_end"]-cost["isolation_listed"]), expected)


if __name__ == "__main__":
    unittest.main()
