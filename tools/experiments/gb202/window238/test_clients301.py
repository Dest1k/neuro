# SPDX-License-Identifier: MIT
"""POLL301 grouped observations and comparison with PAIR294 and REVERSE297, B minus A."""
import json
from pathlib import Path
import unittest

if __package__:
    from .deficit import deficit
    from .envelope import envelope
else:
    from deficit import deficit
    from envelope import envelope


DATA = json.loads(Path(__file__).with_name("clients301-relative.json").read_bytes())
A, B = DATA["A48"], DATA["B59"]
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


def samples(c, own_start):
    times = [c["usage_initial_ns"], *c["chunk_ns"]]
    origin = c["marks_ns"]["start"] if own_start else 0
    return [(t - origin, n) for t, n in zip(times, c["usage_cumulative"], strict=True)]


def weighted_time(rows):
    previous = total = 0
    for time, count in rows:
        total += time * (count - previous)
        previous = count
    return total


class PollClients(unittest.TestCase):
    def test_times_from_common_and_client_starts(self):
        self.assertEqual((DATA["clock"], DATA["origin"], DATA["unit"]),
                         ("CLOCK_BOOTTIME", "earliest client start per leg", "ns"))
        expected = (
            (186630180, 1033931395, 2009378462, 186630180, 1033931395, 2009378462, 847301215),
            (374769750, 1609255694, 2028403818, 373721802, 1608207746, 2027355870, 1234485944),
            (510265634, 1755853513, 2172078093, 509716564, 1755304443, 2171529023, 1245587879),
            (259640415, 1194358053, 2153025434, 259640415, 1194358053, 2153025434, 934717638),
        )
        for leg in A, B:
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
            self.assertEqual(min(c["marks_ns"]["start"] for c in leg["clients"]), 0)
        self.assertEqual(tuple(map(times, A["clients"] + B["clients"])), expected)

    def test_times_by_body_and_by_client(self):
        def changes(ran, control):
            return [difference(times(b), times(a)) for b, a in zip(ran, control, strict=True)]

        # Each tuple contains body, first content, finish from the common
        # start, the same three from the client's start, and body to content.
        self.assertEqual(changes(by_body(B), by_body(A)), [
            (73010235, 160426658, 143646972, 73010235, 160426658, 143646972, 87416423),
            (135495884, 146597819, 143674275, 135994762, 147096697, 144173153, 11101935),
        ])
        self.assertEqual(changes(B["clients"], A["clients"]), [
            (323635454, 721922118, 162699631, 323086384, 721373048, 162150561, 398286664),
            (-115129335, -414897641, 124621616, -114081387, -413849693, 125669564, -299768306),
        ])

    def test_deficit_by_body_and_client(self):
        # Area A ahead, area B ahead, time A ahead, maximum lead.
        first = (27796437212, 0, 718946419, 72)
        for own, body, index in (
                (False, (first, (27674874884, 0, 558688235, 78)),
                 ((36608890331, 0, 1134012534, 90), (21786007606, 2923585841, 500382812, 65))),
                (True, (first, (27770659460, 0, 559187113, 78)),
                 ((36503468891, 0, 1133463464, 84), (21979877986, 2916250205, 501430760, 66)))):
            for left, right, expected in ((by_body(A), by_body(B), body),
                                          (A["clients"], B["clients"], index)):
                for a, b, values in zip(left, right, expected, strict=True):
                    self.assertEqual(deficit(samples(a, own), samples(b, own)), values)

    def test_signed_areas_across_pairs(self):
        # The signed area is the delay in counter-weighted observation time
        # multiplied by 192. Permuting matches preserves the sum, but can
        # change individual signs. Use exact integer counter * ns throughout.
        cases = (
            (294, "A46", "B57", (1425990406, 1168695185), (-7224205143, 9818890734),
             (1425990406, 1321930001), (-7025191575, 9773111982)),
            (297, "A47", "B58", (33302354189, 34028780933), (33302354189, 34028780933),
             (33302354189, 33459921989), (33302354189, 33459921989)),
            (301, "A48", "B59", (27796437212, 27674874884), (36608890331, 18862421765),
             (27796437212, 27770659460), (36503468891, 19063627781)),
        )
        for number, a, b, common_order, common_index, own_order, own_index in cases:
            path = Path(__file__).with_name(f"clients{number}-relative.json")
            data = json.loads(path.read_bytes())
            for key in ("clock", "origin", "unit"):
                self.assertEqual(DATA[key], data[key])
            for own, order, index in ((False, common_order, common_index),
                                      (True, own_order, own_index)):
                self.assertEqual(sum(order), sum(index))
                for left, right, expected in (
                        (by_body(data[a]), by_body(data[b]), order),
                        (data[a]["clients"], data[b]["clients"], index)):
                    for ca, cb, signed in zip(left, right, expected, strict=True):
                        rows_a, rows_b = samples(ca, own), samples(cb, own)
                        self.assertEqual((rows_a[-1][1], rows_b[-1][1]), (192, 192))
                        lead, lag, _, _ = deficit(rows_a, rows_b)
                        self.assertEqual(lead - lag, signed)
                        self.assertEqual(weighted_time(rows_b) - weighted_time(rows_a), signed)

    def test_observed_progress_and_stalls(self):
        # The zero sample preceded content. The subsequent usage samples
        # coincide with observed portions. No individual ITL is available.
        counts = [0, 1, 7, 13, 19, 25, 31, 37, 43, 49, 55, 61, 67, 73, 79, 85, 91, 97,
                  103, 109, 115, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 192]
        expected = ((554990512, [7, 13]), (22397528, [1, 7]),
                    (22349220, [1, 7]), (541083707, [7, 13]))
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
        for leg, distance in ((A, 1382924), (B, 1231284)):
            first, second = by_body(leg)
            self.assertEqual(second["chunk_ns"][0] - first["chunk_ns"][2], distance)

    def test_wall_and_overlaps_in_body_order(self):
        fields = ("start", "body", "content_first", "content_last", "finish")
        for leg, order, overlap, elapsed in (
                (A, (0, 1), (1634445910, 394615864), 2028403818),
                (B, (1, 0), (1642662960, 391358549), 2172078093)):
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
        self.assertEqual(DATA["B59_minus_A48_ns"], delta)
        parts = tuple(delta.values())
        self.assertEqual(parts, (73010235, 62485649, 11101935, -3184844, 261300))
        self.assertEqual((sum(parts[:2]), sum(parts[2:]), sum(parts)),
                         (135495884, 8178391, 143674275))
        self.assertEqual(sum(parts), B["elapsed_ns"] - A["elapsed_ns"])

    def test_worker_handoff(self):
        for c, gap in zip(by_body(A), (3128750, 2402470), strict=True):
            self.assertNotIn("worker_marks_ns", c)
            m = c["marks_ns"]
            self.assertEqual(m["body"] - m["before_body_record"], gap)
        expected = ((48627726, 153294067, 23638199, 139781),
                    (54640438, 161749422, 23969174, 210060))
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
                (A, (197565036, 177075878, 176178828, 171557748, 949744)),
                (B, (198307341, 175826862, 174814482, 170588620, 1007927))):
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
