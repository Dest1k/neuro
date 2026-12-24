# SPDX-License-Identifier: MIT
"""Recompute the reverse pair using the same clock and boundaries as PAIR283."""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


def observations(number):
    return json.loads(Path(__file__).with_name(f"clients{number}-relative.json").read_bytes())


DATA = observations(285)
A, B = DATA["A45"], DATA["B54"]
PHASES = ("to_first_body", "between_bodies", "second_body_to_first_content",
          "second_first_to_last_content", "second_last_content_to_finish")


def measure(leg):
    fields = ("start", "body", "content_first", "content_last", "finish")
    return envelope(tuple(tuple(c["marks_ns"][k] for k in fields) for c in leg["clients"]))


class ReversePair(unittest.TestCase):
    def test_clients(self):
        # Client index and body order are independent. Compare streams by
        # index here and the two-client critical path by body order below.
        expected = (
            (1500477028, 1125563012, 1757378, 17256312),
            (1007063887, 817827329, 3006304, 477337820),
            (1142523642, 808953686, 82719334, 501174952),
            (1654639895, 971828640, 92725784, 17327587),
        )
        self.assertEqual(DATA["clock"], "CLOCK_BOOTTIME")
        self.assertEqual(DATA["unit"], "ns")
        for leg in A, B:
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
            self.assertEqual(min(c["marks_ns"]["start"] for c in leg["clients"]), 0)
        for c, values in zip(A["clients"] + B["clients"], expected):
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            self.assertEqual((len(chunks), chunks[0], chunks[-1]),
                             (33, m["content_first"], m["content_last"]))
            times = [m[k] for k in ("start", "headers_sent", "interim", "before_body_snapshot",
                                    "before_body_record", "body", "sent", "headers")]
            times += [c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(0 <= a < b for a, b in zip(times, times[1:])))
            # Initial usage is zero. Subsequent counts correspond to content
            # portions, so these gaps do not identify per-token latencies.
            self.assertEqual(c["usage_cumulative"], [0, *range(1, 192, 6), 192])
            self.assertEqual(len(c["usage_cumulative"]), len(chunks) + 1)
            self.assertEqual(c["max_gap_ns"], max(b-a for a, b in zip(chunks, chunks[1:])))
            self.assertEqual((chunks[0]-m["start"], chunks[0]-m["body"],
                              m["body"]-m["before_body_record"], c["max_gap_ns"]), values)

    def test_overlaps_and_elapsed_time(self):
        for leg, order, overlap, elapsed in (
                (A, (1, 0), (1494637828, 364294976), 1890188598),
                (B, (0, 1), (1337623576, 360925612), 2040620876)):
            obs = measure(leg)
            self.assertEqual(obs["body_order"], order)
            self.assertEqual(leg["body_order"], [i+1 for i in order])
            self.assertEqual(obs["finishers"], (order[-1],))
            self.assertEqual(obs["wall"], elapsed)
            self.assertEqual(leg["elapsed_ns"], elapsed)
            self.assertEqual(leg["phases_ns"], dict(zip(PHASES, obs["parts"])))
            self.assertEqual(sum(obs["parts"]), elapsed)
            first, second = [leg["clients"][i] for i in order]
            chunks = first["chunk_ns"]
            self.assertEqual(chunks[2]-chunks[1], first["max_gap_ns"])
            marks = [first["marks_ns"], second["marks_ns"]]
            body_overlap = min(m["eof"] for m in marks) - max(m["body"] for m in marks)
            self.assertEqual((body_overlap, obs["content_overlap"]), overlap)
            self.assertEqual(leg["overlap_ns"], dict(body_to_eof=overlap[0], content=overlap[1]))

    def test_differences_in_both_orders(self):
        previous = observations(283)
        self.assertEqual(DATA["origin"], previous["origin"])
        self.assertEqual(DATA["clock"], previous["clock"])
        self.assertEqual(DATA["unit"], previous["unit"])
        # Both pairs use B minus A, including when A ran first.
        for pair, b, a, before, after in (
                (previous, "B53", "A44", 259870701, 72705139),
                (DATA, "B54", "A45", 306890434, -156458156)):
            ran, control = measure(pair[b]), measure(pair[a])
            parts = tuple(x-y for x, y in zip(ran["parts"], control["parts"]))
            self.assertEqual(pair[f"{b}_minus_{a}_ns"], dict(zip(PHASES, parts)))
            self.assertEqual((sum(parts[:2]), sum(parts[2:])), (before, after))
            self.assertEqual(sum(parts), ran["wall"]-control["wall"])
        self.assertEqual(tuple(DATA["B54_minus_A45_ns"][k] for k in PHASES),
                         (144333398, 162557036, -153734372, -2711825, -11959))

    def test_worker_handoff(self):
        for c, expected in zip(B["clients"], ((82585728, 133606), (92533082, 192702))):
            m, w = c["marks_ns"], c["worker_marks_ns"]
            self.assertTrue(m["interim"] < w["bridge_start"] < w["bridge_confirmed"]
                            < m["before_body_snapshot"] < m["before_body_record"]
                            < w["handoff"] < m["body"])
            self.assertEqual((w["handoff"]-m["before_body_record"], m["body"]-w["handoff"]),
                             expected)
        for c in A["clients"]:
            self.assertNotIn("worker_marks_ns", c)

    def test_delivery_after_clients(self):
        # Use the gateway row inside the final read, before the later record.
        for leg, expected in (
                (A, (195384664, 176089671, 175235850, 168855427, 913098)),
                (B, (200817944, 177835307, 176443145, 169577300, 984964))):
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
