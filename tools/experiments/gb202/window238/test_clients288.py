# SPDX-License-Identifier: MIT
"""Recompute the single diagnostic run on the clients' CLOCK_BOOTTIME axis."""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


DATA = json.loads(Path(__file__).with_name("clients288-relative.json").read_bytes())
RUN = DATA["B55"]
CLIENTS = RUN["clients"]


class DiagnosticClients(unittest.TestCase):
    def test_body_order_and_wall(self):
        self.assertEqual(set(DATA), {"clock", "unit", "origin", "B55"})
        self.assertEqual(DATA["clock"], "CLOCK_BOOTTIME")
        self.assertEqual(DATA["unit"], "ns")
        self.assertEqual([c["index"] for c in CLIENTS], [1, 2])
        keys = ("start", "body", "content_first", "content_last", "finish")
        rows = tuple(tuple(c["marks_ns"][k] for k in keys) for c in CLIENTS)
        self.assertEqual((rows[0][0], rows[1][0]), (0, 1963074))
        result = envelope(rows)
        self.assertEqual(result["body_order"], (0, 1))
        self.assertEqual(RUN["body_order"], [1, 2])
        self.assertEqual(result["finishers"], (1,))
        self.assertEqual(result["parts"], (344466347, 338858142, 981861431, 385780534, 4217884))
        parts = ("to_first_body", "between_bodies", "second_body_to_first_content",
                 "second_first_to_last_content", "second_last_content_to_finish")
        self.assertEqual(dict(zip(parts, result["parts"])), RUN["phases_ns"])
        self.assertEqual(sum(result["parts"]), result["wall"])
        self.assertEqual(result["wall"], RUN["elapsed_ns"])
        self.assertEqual(result["wall"], 2055184338)
        m1, m2 = (c["marks_ns"] for c in CLIENTS)
        overlap = min(m1["eof"], m2["eof"]) - max(m1["body"], m2["body"])
        self.assertEqual((overlap, result["content_overlap"]), (1351736296, 364972940))
        self.assertEqual(RUN["overlap_ns"], dict(body_to_eof=overlap, content=result["content_overlap"]))

    def test_boot_handoff(self):
        # The record time precedes the sync. The handoff mark is inside
        # Worker.still. Do not mix in any perf_counter fence timestamps.
        for c, expected in zip(CLIENTS, (
                (344466347, 51187561, 176543899, 86940216, 188338),
                (683324489, 57428010, 165009400, 91329304, 196727))):
            m, w = c["marks_ns"], c["worker_marks_ns"]
            order = [m["start"], m["headers_sent"], m["interim"], w["bridge_start"],
                     w["bridge_confirmed"], m["before_body_snapshot"], m["before_body_record"],
                     w["handoff"], m["body"], m["sent"], m["headers"]]
            self.assertTrue(all(0 <= a < b for a, b in zip(order, order[1:])))
            self.assertEqual((m["body"], w["bridge_confirmed"]-w["bridge_start"],
                              m["before_body_record"]-w["bridge_confirmed"],
                              w["handoff"]-m["before_body_record"], m["body"]-w["handoff"]), expected)

    def test_grouped_progress(self):
        # Counters are cumulative. The 33 observed portions do not identify
        # individual arrival times of the 192 output tokens.
        for c, expected in zip(CLIENTS, (
                (1180348840, 835882493, 849810020, 467691401, 7, 13),
                (1663222846, 981861431, 385780534, 17542509, 1, 7))):
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            self.assertEqual((len(chunks), chunks[0], chunks[-1]),
                             (33, m["content_first"], m["content_last"]))
            times = [m["headers"], c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
            counts = c["usage_cumulative"]
            self.assertEqual(counts, [0, *range(1, 192, 6), 192])
            self.assertEqual(len(counts), len(chunks)+1)
            gap, index = max((b-a, i) for i, (a, b) in enumerate(zip(chunks, chunks[1:])))
            self.assertEqual(gap, c["max_gap_ns"])
            self.assertEqual((chunks[0]-m["start"], chunks[0]-m["body"], chunks[-1]-chunks[0],
                              gap, counts[index+1], counts[index+2]), expected)
        self.assertEqual(CLIENTS[1]["chunk_ns"][0] - CLIENTS[0]["chunk_ns"][2], 1180746)

    def test_delivery_after_clients(self):
        spans, isolation = RUN["delivery_spans_ns"], RUN["delivery_isolation_ns"]
        start, end = spans["parallel"]
        lo, hi = spans["firewall"]
        for key in ("status_before", "metrics", "status_after", "timer", "verifier"):
            left, right = spans[key]
            self.assertTrue(start < left < right < hi < end)
        # Use the gateway sample inside final_read, before the later record.
        ordered = [RUN["elapsed_ns"], *spans["delivered"], *spans["wait"], start, lo,
                   isolation["isolation_start"], isolation["isolation_listed"],
                   isolation["isolation_end"], hi, end, spans["final_read"][0],
                   RUN["settled_row_ns"], spans["final_read"][1]]
        self.assertEqual(ordered, sorted(ordered))
        self.assertEqual((RUN["settled_row_ns"]-RUN["elapsed_ns"], end-start, hi-lo,
                          isolation["isolation_listed"]-isolation["isolation_start"],
                          isolation["isolation_end"]-isolation["isolation_listed"]),
                         (129832343, 108107101, 106029895, 101413678, 950020))


if __name__ == "__main__":
    unittest.main()
