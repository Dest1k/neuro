# SPDX-License-Identifier: MIT
"""PAIR294 grouped observations. All differences use B57 minus A46."""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


DATA = json.loads(Path(__file__).with_name("clients294-relative.json").read_bytes())
A, B = DATA["A46"], DATA["B57"]
PHASES = ("to_first_body", "between_bodies", "second_body_to_first_content",
          "second_first_to_last_content", "second_last_content_to_finish")


def by_body(leg):
    return sorted(leg["clients"], key=lambda c: c["marks_ns"]["body"])


def times(client):
    m = client["marks_ns"]
    return (m["body"], m["content_first"], m["finish"],
            m["body"] - m["start"], m["content_first"] - m["start"],
            m["finish"] - m["start"], m["content_first"] - m["body"])


def difference(ran, control):
    return tuple(x - y for x, y in zip(ran, control, strict=True))


class PairClients(unittest.TestCase):
    def test_times_from_common_and_client_starts(self):
        self.assertEqual((DATA["clock"], DATA["origin"], DATA["unit"]),
                         ("CLOCK_BOOTTIME", "earliest client start per leg", "ns"))
        # Original client indices. The second body was sent by different clients.
        expected = (
            (387217620, 1639611510, 2038475550, 386181091, 1638574981, 2037439021, 1252393890),
            (190437425, 1071458172, 2019201464, 190437425, 1071458172, 2019201464, 881020747),
            (256645257, 1109653420, 2025059260, 256645257, 1109653420, 2025059260, 853008163),
            (505117165, 1646747393, 2045006996, 504878734, 1646508962, 2044768565, 1141630228),
        )
        for leg in A, B:
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
            self.assertEqual(min(c["marks_ns"]["start"] for c in leg["clients"]), 0)
        self.assertEqual(tuple(map(times, A["clients"] + B["clients"])), expected)
        paired = zip(by_body(B), by_body(A), strict=True)
        self.assertEqual([difference(times(b), times(a)) for b, a in paired], [
            (66207832, 38195248, 5857796, 66207832, 38195248, 5857796, -28012584),
            (117899545, 7135883, 6531446, 118697643, 7933981, 7329544, -110763662),
        ])

    def test_observed_progress_and_stalls(self):
        # The zero sample preceded content. Each subsequent observed counter
        # shared a timestamp with one portion. Keep the two 12-token jumps.
        a1 = [0, 1, 7, 13, 19, 25, 31, 43, 49, 55, 61, 67, 73, 79, 85, 91, 97,
              103, 109, 115, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 192]
        a2 = [0, 1, 7, 13, 19, 25, 31, 37, 43, 55, 61, 67, 73, 79, 85, 91, 97,
              103, 109, 115, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 192]
        b = [0, 1, 7, 13, 19, 25, 31, 37, 43, 49, 55, 61, 67, 73, 79, 85, 91, 97,
             103, 109, 115, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 192]
        expected = ((a1, 30282376, [31, 43]), (a2, 553996910, [7, 13]),
                    (b, 517117160, [7, 13]), (b, 18167811, [1, 7]))
        for c, (counts, gap, limits) in zip(A["clients"] + B["clients"], expected, strict=True):
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            m, chunks = c["marks_ns"], c["chunk_ns"]
            self.assertEqual((chunks[0], chunks[-1]), (m["content_first"], m["content_last"]))
            self.assertEqual(c["usage_cumulative"], counts)
            self.assertEqual(len(chunks) + 1, len(counts))
            marks = [m[k] for k in ("start", "headers_sent", "interim", "before_body_snapshot",
                                    "before_body_record", "body", "sent", "headers")]
            marks += [c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(0 <= x < y for x, y in zip(marks, marks[1:])))
            gaps = [y-x for x, y in zip(chunks, chunks[1:])]
            self.assertEqual((max(gaps), c["max_gap_ns"]), (gap, gap))
            i = gaps.index(gap) + 1
            self.assertEqual(counts[i:i+2], limits)
        for leg, distance in ((A, 1214212), (B, 957782)):
            first, second = by_body(leg)
            self.assertEqual(second["chunk_ns"][0] - first["chunk_ns"][2], distance)

    def test_wall_and_overlaps_in_body_order(self):
        fields = ("start", "body", "content_first", "content_last", "finish")
        for leg, order, overlap, elapsed in (
                (A, (1, 0), (1631868508, 373993007), 2038475550),
                (B, (0, 1), (1519841340, 373237416), 2045006996)):
            marks = [c["marks_ns"] for c in leg["clients"]]
            obs = envelope(tuple(tuple(m[k] for k in fields) for m in marks))
            self.assertEqual(obs["body_order"], order)
            self.assertEqual(leg["body_order"], [i+1 for i in order])
            self.assertEqual(obs["finishers"], (order[-1],))
            self.assertEqual((leg["elapsed_ns"], obs["wall"]), (elapsed, elapsed))
            self.assertEqual(leg["phases_ns"], dict(zip(PHASES, obs["parts"], strict=True)))
            self.assertEqual(sum(obs["parts"]), elapsed)
            body_overlap = min(m["eof"] for m in marks) - max(m["body"] for m in marks)
            self.assertEqual((body_overlap, obs["content_overlap"]), overlap)
            self.assertEqual(leg["overlap_ns"], dict(body_to_eof=overlap[0], content=overlap[1]))
        delta = {k: B["phases_ns"][k] - A["phases_ns"][k] for k in PHASES}
        self.assertEqual(DATA["B57_minus_A46_ns"], delta)
        parts = tuple(delta.values())
        self.assertEqual(parts, (66207832, 51691713, -110763662, -1079471, 475034))
        self.assertEqual((sum(parts[:2]), sum(parts[2:]), sum(parts)),
                         (117899545, -111368099, 6531446))
        self.assertEqual(sum(parts), B["elapsed_ns"] - A["elapsed_ns"])

    def test_worker_handoff(self):
        for c, gap in zip(by_body(A), (1878013, 2195440), strict=True):
            self.assertNotIn("worker_marks_ns", c)
            m = c["marks_ns"]
            self.assertEqual(m["body"] - m["before_body_record"], gap)
        expected = ((51938467, 156157435, 21431354, 165524),
                    (54256220, 162778379, 17600736, 204405))
        for c, spans in zip(by_body(B), expected, strict=True):
            m, w = c["marks_ns"], c["worker_marks_ns"]
            self.assertTrue(m["interim"] < w["bridge_start"] < w["bridge_confirmed"]
                            < m["before_body_snapshot"] < m["before_body_record"]
                            < w["handoff"] < m["body"])
            self.assertEqual((w["bridge_confirmed"] - w["bridge_start"],
                              m["before_body_record"] - w["bridge_confirmed"],
                              w["handoff"] - m["before_body_record"], m["body"] - w["handoff"]),
                             spans)

    def test_delivery_after_clients(self):
        for leg, expected in (
                (A, (195587666, 176436186, 175398898, 170710468, 962186)),
                (B, (201205304, 178793782, 177818512, 169672156, 1071436))):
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
