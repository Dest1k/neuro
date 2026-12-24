# SPDX-License-Identifier: MIT
"""Recompute the B56 client trace and describe it alongside B55.

Both observations used Kraken. Neither is an inference-only control.
"""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


def observations(number, name):
    data = json.loads(Path(__file__).with_name(f"clients{number}-relative.json").read_bytes())
    if (data["clock"], data["unit"], data["origin"]) != (
            "CLOCK_BOOTTIME", "ns", "earliest client start per leg"):
        raise ValueError("incompatible clock or origin")
    return data[name]


B55 = observations(288, "B55")
B56 = observations(291, "B56")


def by_body(run):
    return sorted(run["clients"], key=lambda c: c["marks_ns"]["body"])


class DeltaClients(unittest.TestCase):
    def test_elapsed_in_body_order(self):
        phases = ("to_first_body", "between_bodies", "second_body_to_first_content",
                  "second_first_to_last_content", "second_last_content_to_finish")
        keys = ("start", "body", "content_first", "content_last", "finish")
        for run in (B55, B56):
            self.assertEqual([c["index"] for c in run["clients"]], [1, 2])
            rows = tuple(tuple(c["marks_ns"][k] for k in keys) for c in run["clients"])
            result = envelope(rows)
            self.assertEqual(min(row[0] for row in rows), 0)
            self.assertEqual(result["body_order"], (0, 1))
            self.assertEqual(run["body_order"], [1, 2])
            self.assertEqual(result["finishers"], (1,))
            self.assertEqual(dict(zip(phases, result["parts"])), run["phases_ns"])
            self.assertEqual(sum(result["parts"]), result["wall"])
            self.assertEqual(result["wall"], run["elapsed_ns"])
            a, b = (c["marks_ns"] for c in run["clients"])
            overlap = min(a["eof"], b["eof"]) - max(a["body"], b["body"])
            self.assertEqual(run["overlap_ns"], dict(body_to_eof=overlap,
                                                       content=result["content_overlap"]))
        self.assertEqual(B56["overlap_ns"], dict(body_to_eof=1745808341, content=371014529))
        self.assertEqual((B55["elapsed_ns"], B56["elapsed_ns"]), (2055184338, 2320826247))
        diff = tuple(B56["phases_ns"][k] - B55["phases_ns"][k] for k in phases)
        self.assertEqual(diff, (-62078976, -66091180, 388033278, 6020766, -241979))
        self.assertEqual((sum(diff[:2]), sum(diff[2:]), sum(diff)),
                         (-128170156, 393812065, 265641909))

    def test_marks_before_body(self):
        for c, expected in zip(by_body(B56), (
                (282387371, 52273213, 172562516, 24410970, 162699),
                (555154333, 53870829, 185595566, 22741058, 177842))):
            m, w = c["marks_ns"], c["worker_marks_ns"]
            order = [m["start"], m["headers_sent"], m["interim"], w["bridge_start"],
                     w["bridge_confirmed"], m["before_body_snapshot"], m["before_body_record"],
                     w["handoff"], m["body"], m["sent"], m["headers"]]
            self.assertTrue(all(0 <= a < b for a, b in zip(order, order[1:])))
            self.assertEqual((m["body"], w["bridge_confirmed"]-w["bridge_start"],
                              m["before_body_record"]-w["bridge_confirmed"],
                              w["handoff"]-m["before_body_record"], m["body"]-w["handoff"]), expected)

    def test_per_stream_progress(self):
        # The usage samples correspond to portions of content. No per-token
        # timestamps are inferred from the increments in the cumulative count.
        for c, expected in zip(by_body(B56), (
                (1169301651, 886914280, 2301059482, 732536079, 7, 13),
                (1922284827, 1369894709, 2318062032, 21635970, 1, 7))):
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            self.assertEqual((len(chunks), chunks[0], chunks[-1]),
                             (33, m["content_first"], m["content_last"]))
            times = [m["headers"], c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
            counts = c["usage_cumulative"]
            self.assertEqual(counts, [0, *range(1, 192, 6), 192])
            self.assertEqual(len(counts), len(chunks) + 1)
            gap, index = max((b-a, i) for i, (a, b) in enumerate(zip(chunks, chunks[1:])))
            self.assertEqual(gap, c["max_gap_ns"])
            self.assertEqual((chunks[0]-m["start"], chunks[0]-m["body"], m["finish"]-m["start"],
                              gap, counts[index+1], counts[index+2]), expected)

    def test_user_times_are_measured_from_each_start(self):
        def client_times(c):
            m = c["marks_ns"]
            return m["content_first"]-m["start"], m["finish"]-m["start"], c["max_gap_ns"]

        for old, new, expected in zip(by_body(B55), by_body(B56), (
                (-11047189, 265892217, 264844678), (259061981, 264840768, 4093461))):
            self.assertEqual(tuple(b-a for a, b in zip(client_times(old), client_times(new))), expected)
        # These events occur in overlapping streams and are not additive.
        for run, offset in ((B55, 1180746), (B56, 1349051)):
            first, second = by_body(run)
            self.assertEqual(second["chunk_ns"][0] - first["chunk_ns"][2], offset)

    def test_delivery_after_clients(self):
        spans, isolation = B56["delivery_spans_ns"], B56["delivery_isolation_ns"]
        start, end = spans["parallel"]
        lo, hi = spans["firewall"]
        for key in ("status_before", "metrics", "status_after", "timer", "verifier"):
            left, right = spans[key]
            self.assertTrue(start < left < right < hi < end)
        ordered = [B56["elapsed_ns"], *spans["delivered"], *spans["wait"], start, lo,
                   isolation["isolation_start"], isolation["isolation_listed"],
                   isolation["isolation_end"], hi, end, spans["final_read"][0],
                   B56["settled_row_ns"], spans["final_read"][1]]
        self.assertEqual(ordered, sorted(ordered))
        self.assertEqual((B56["settled_row_ns"]-B56["elapsed_ns"], end-start, hi-lo,
                          isolation["isolation_listed"]-isolation["isolation_start"],
                          isolation["isolation_end"]-isolation["isolation_listed"]),
                         (210719371, 188442178, 187563715, 171495543, 969672))


if __name__ == "__main__":
    unittest.main()
