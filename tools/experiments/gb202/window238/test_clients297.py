# SPDX-License-Identifier: MIT
"""REVERSE297 grouped observations and comparison with PAIR294, B minus A."""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


DATA = json.loads(Path(__file__).with_name("clients297-relative.json").read_bytes())
A, B = DATA["A47"], DATA["B58"]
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


class ReverseClients(unittest.TestCase):
    def test_times_from_common_and_client_starts(self):
        self.assertEqual((DATA["clock"], DATA["origin"], DATA["unit"]),
                         ("CLOCK_BOOTTIME", "earliest client start per leg", "ns"))
        expected = (
            (180552081, 1061265001, 2053595365, 180552081, 1061265001, 2053595365, 880712920),
            (372775329, 1621666587, 2075571407, 370935564, 1619826822, 2073731642, 1248891258),
            (257125836, 1082872506, 2205239644, 257125836, 1082872506, 2205239644, 825746670),
            (512872456, 1819487032, 2225224232, 508069884, 1814684460, 2220421660, 1306614576),
        )
        for leg in A, B:
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
            self.assertEqual(min(c["marks_ns"]["start"] for c in leg["clients"]), 0)
        self.assertEqual(tuple(map(times, A["clients"] + B["clients"])), expected)

    def test_both_pairs_by_body_and_by_client(self):
        old = json.loads(Path(__file__).with_name("clients294-relative.json").read_bytes())
        for key in ("clock", "origin", "unit"):
            self.assertEqual(DATA[key], old[key])

        def changes(ran, control):
            return [difference(times(b), times(a)) for b, a in zip(ran, control, strict=True)]

        # Each tuple contains body, first content, finish from the common
        # start, the same three from the client's start, and body to content.
        a, b = old["A46"], old["B57"]
        self.assertEqual([leg["body_order"] for leg in (a, b, A, B)],
                         [[2, 1], [1, 2], [1, 2], [1, 2]])
        self.assertEqual(changes(by_body(b), by_body(a)), [
            (66207832, 38195248, 5857796, 66207832, 38195248, 5857796, -28012584),
            (117899545, 7135883, 6531446, 118697643, 7933981, 7329544, -110763662),
        ])
        self.assertEqual(changes(b["clients"], a["clients"]), [
            (-130572363, -529958090, -13416290, -129535834, -528921561, -12379761, -399385727),
            (314679740, 575289221, 25805532, 314441309, 575050790, 25567101, 260609481),
        ])
        reverse = changes(by_body(B), by_body(A))
        self.assertEqual(reverse, changes(B["clients"], A["clients"]))
        self.assertEqual(reverse, [
            (76573755, 21607505, 151644279, 76573755, 21607505, 151644279, -54966250),
            (140097127, 197820445, 149652825, 137134320, 194857638, 146690018, 57723318),
        ])

    def test_observed_progress_and_stalls(self):
        # The zero sample preceded content. The subsequent usage samples
        # coincide with observed portions. No individual ITL is available.
        counts = [0, 1, 7, 13, 19, 25, 31, 37, 43, 49, 55, 61, 67, 73, 79, 85, 91, 97,
                  103, 109, 115, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 192]
        expected = ((546474396, [7, 13]), (24147898, [1, 7]),
                    (724498429, [7, 13]), (25970320, [1, 7]))
        for c, (gap, limits) in zip(A["clients"] + B["clients"], expected, strict=True):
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
        for leg, distance in ((A, 973462), (B, 1461851)):
            first, second = by_body(leg)
            self.assertEqual(second["chunk_ns"][0] - first["chunk_ns"][2], distance)

    def test_wall_and_overlaps_in_body_order(self):
        fields = ("start", "body", "content_first", "content_last", "finish")
        for leg, order, overlap, elapsed in (
                (A, (0, 1), (1680725900, 427564845), 2075571407),
                (B, (0, 1), (1692279224, 380818028), 2225224232)):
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
        self.assertEqual(DATA["B58_minus_A47_ns"], delta)
        parts = tuple(delta.values())
        self.assertEqual(parts, (76573755, 63523372, 57723318, -48605333, 437713))
        self.assertEqual((sum(parts[:2]), sum(parts[2:]), sum(parts)),
                         (140097127, 9555698, 149652825))
        self.assertEqual(sum(parts), B["elapsed_ns"] - A["elapsed_ns"])

    def test_worker_handoff(self):
        for c, gap in zip(by_body(A), (1750024, 3017940), strict=True):
            self.assertNotIn("worker_marks_ns", c)
            m = c["marks_ns"]
            self.assertEqual(m["body"] - m["before_body_record"], gap)
        expected = ((50053691, 170180805, 20894735, 144540),
                    (52707151, 166383698, 21685978, 191244))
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
                (A, (195495187, 175886207, 174903244, 170201620, 909260)),
                (B, (203710594, 175315178, 174188778, 169126756, 999747))):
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
