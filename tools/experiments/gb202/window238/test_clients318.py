# SPDX-License-Identifier: MIT
"""PAIR318 client observations. Deltas are B63 minus A52, with separate leg origins."""
import json
from pathlib import Path
import unittest

if __package__:
    from .deficit import deficit
    from .envelope import envelope
else:
    from deficit import deficit
    from envelope import envelope


DATA = json.loads(Path(__file__).with_name("clients318-relative.json").read_bytes())
A, B = DATA["A52"], DATA["B63"]
PHASES = ("to_first_body", "between_bodies", "second_body_to_first_content",
          "second_first_to_last_content", "second_last_content_to_finish")


def by_body(leg):
    return sorted(leg["clients"], key=lambda c: c["marks_ns"]["body"])


def times(client):
    m = client["marks_ns"]
    return (m["body"], m["content_first"], m["finish"],
            m["body"] - m["start"], m["content_first"] - m["start"],
            m["finish"] - m["start"], m["content_first"] - m["body"])


def samples(client, own_start):
    times = [client["usage_initial_ns"], *client["chunk_ns"]]
    origin = client["marks_ns"]["start"] if own_start else 0
    return [(t - origin, n) for t, n in zip(times, client["usage_cumulative"], strict=True)]


def weighted_time(rows):
    previous = total = 0
    for time, count in rows:
        total += time * (count - previous)
        previous = count
    return total


class Pair318Clients(unittest.TestCase):
    def test_comparable_grouped_observations(self):
        self.assertEqual((DATA["clock"], DATA["origin"], DATA["unit"]),
                         ("CLOCK_BOOTTIME", "earliest client start per leg", "ns"))
        for leg in A, B:
            self.assertEqual([c["index"] for c in leg["clients"]], [1, 2])
            self.assertEqual(min(c["marks_ns"]["start"] for c in leg["clients"]), 0)

        # A zero sample precedes the 33 portions. Only grouped progress is available.
        counts = [0, *range(1, 192, 6), 192]
        expected = ((542188349, [7, 13]), (22732749, [1, 7]),
                    (18214307, [1, 7]), (548383733, [7, 13]))
        for c, (gap, limits) in zip(A["clients"] + B["clients"], expected, strict=True):
            self.assertEqual((c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]),
                             (371, 256, 192))
            chunks, m = c["chunk_ns"], c["marks_ns"]
            self.assertEqual((chunks[0], chunks[-1]), (m["content_first"], m["content_last"]))
            self.assertEqual(c["usage_cumulative"], counts)
            self.assertEqual(len(chunks), 33)
            marks = [m[k] for k in ("start", "headers_sent", "interim", "before_body_snapshot",
                                    "before_body_record", "body", "sent", "headers")]
            marks += [c["usage_initial_ns"], *chunks, m["done"], m["eof"], m["finish"]]
            self.assertTrue(all(0 <= x < y for x, y in zip(marks, marks[1:])))
            gaps = [y - x for x, y in zip(chunks, chunks[1:])]
            self.assertEqual((max(gaps), c["max_gap_ns"]), (gap, gap))
            i = gaps.index(gap) + 1
            self.assertEqual(counts[i:i+2], limits)
        for leg, distance in ((A, 1383596), (B, 1159855)):
            first, second = by_body(leg)
            self.assertEqual(second["chunk_ns"][0] - first["chunk_ns"][2], distance)

    def test_times_by_body_and_by_client(self):
        # Body, first content and finish measured from the leg start, then
        # from the client's own start, followed by body to first content.
        expected = (
            (193421172, 1075043556, 2045143087, 193421172, 1075043556, 2045143087, 881622384),
            (383632676, 1631822399, 2049269174, 381126464, 1629316187, 2046762962, 1248189723),
            (519659754, 1635142472, 2054376999, 513635133, 1629117851, 2048352378, 1115482718),
            (273435952, 1067840986, 2034963947, 273435952, 1067840986, 2034963947, 794405034),
        )
        self.assertEqual(tuple(map(times, A["clients"] + B["clients"])), expected)

        def changes(ran, control):
            return [tuple(x - y for x, y in zip(times(b), times(a), strict=True))
                    for b, a in zip(ran, control, strict=True)]

        self.assertEqual(changes(by_body(B), by_body(A)), [
            (80014780, -7202570, -10179140, 80014780, -7202570, -10179140, -87217350),
            (136027078, 3320073, 5107825, 132508669, -198336, 1589416, -132707005),
        ])
        self.assertEqual(changes(B["clients"], A["clients"]), [
            (326238582, 560098916, 9233912, 320213961, 554074295, 3209291, 233860334),
            (-110196724, -563981413, -14305227, -107690512, -561475201, -11799015, -453784689),
        ])

    def test_deficit_by_body_and_by_client(self):
        # Area A ahead, area B ahead, time A ahead, maximum lead.
        first = (766188949, 42418850, 128671536, 6)
        for own, body, index, total in (
                (False, (first, (812140359, 21797772, 139057246, 6)),
                 ((9596596586, 0, 975536519, 18), (0, 8082483900, 0, 0)), 1514112686),
                (True, (first, (261345423, 146537364, 43904961, 6)),
                 ((8439869354, 0, 969511898, 18), (0, 7601291196, 0, 0)), 838578158)):
            for left, right, expected in ((by_body(A), by_body(B), body),
                                          (A["clients"], B["clients"], index)):
                signed = 0
                for a, b, values in zip(left, right, expected, strict=True):
                    rows_a, rows_b = samples(a, own), samples(b, own)
                    observed = deficit(rows_a, rows_b)
                    self.assertEqual(observed, values)
                    # Integrating A - B gives the change in weighted observation
                    # time B - A. Reordering matches preserves only the total.
                    area = observed[0] - observed[1]
                    self.assertEqual(area, weighted_time(rows_b) - weighted_time(rows_a))
                    signed += area
                self.assertEqual(signed, total)

    def test_wall_and_overlaps_in_body_order(self):
        fields = ("start", "body", "content_first", "content_last", "finish")
        for leg, order, overlap, elapsed in (
                (A, (0, 1), (1661407987, 391891380), 2049269174),
                (B, (1, 0), (1515253041, 394411574), 2054376999)):
            marks = [c["marks_ns"] for c in leg["clients"]]
            obs = envelope(tuple(tuple(m[k] for k in fields) for m in marks))
            self.assertEqual(obs["body_order"], order)
            self.assertEqual(leg["body_order"], [i + 1 for i in order])
            self.assertEqual(obs["finishers"], (order[-1],))
            self.assertEqual((leg["elapsed_ns"], obs["wall"]), (elapsed, elapsed))
            self.assertEqual(leg["phases_ns"], dict(zip(PHASES, obs["parts"], strict=True)))
            self.assertEqual(sum(obs["parts"]), elapsed)
            body_overlap = min(m["eof"] for m in marks) - max(m["body"] for m in marks)
            self.assertEqual((body_overlap, obs["content_overlap"]), overlap)
            self.assertEqual(leg["overlap_ns"], dict(body_to_eof=overlap[0], content=overlap[1]))
        delta = {k: B["phases_ns"][k] - A["phases_ns"][k] for k in PHASES}
        self.assertEqual(DATA["B63_minus_A52_ns"], delta)
        parts = tuple(delta.values())
        self.assertEqual(parts, (80014780, 56012298, -132707005, 2282679, -494927))
        self.assertEqual((sum(parts[:2]), sum(parts[2:]), sum(parts)),
                         (136027078, -130919253, 5107825))
        self.assertEqual(sum(parts), B["elapsed_ns"] - A["elapsed_ns"])

    def test_worker_handoff(self):
        for c, gap in zip(by_body(A), (1937452, 1746780), strict=True):
            self.assertNotIn("worker_marks_ns", c)
            m = c["marks_ns"]
            self.assertEqual(m["body"] - m["before_body_record"], gap)
        expected = ((53020932, 169612228, 20553692, 144880),
                    (48253182, 162145904, 21346108, 162246))
        for c, spans in zip(by_body(B), expected, strict=True):
            m, w = c["marks_ns"], c["worker_marks_ns"]
            self.assertTrue(m["interim"] < w["bridge_start"] < w["bridge_confirmed"]
                            < m["before_body_snapshot"] < m["before_body_record"]
                            < w["handoff"] < m["body"])
            self.assertEqual((w["bridge_confirmed"] - w["bridge_start"],
                              m["before_body_record"] - w["bridge_confirmed"],
                              w["handoff"] - m["before_body_record"], m["body"] - w["handoff"]),
                             spans)

    def test_delivery_boundaries(self):
        for leg, confirmation, expected in (
                (A, 2065772794, (196100889, 176418369, 175418166, 170440511, 970304)),
                (B, 2072657114, (206608256, 178061896, 177027184, 173126290, 1010525))):
            spans, cost = leg["delivery_spans_ns"], leg["delivery_isolation_ns"]
            start, end = spans["parallel"]
            lo, hi = spans["firewall"]
            for key in ("status_before", "metrics", "status_after", "timer", "verifier"):
                left, right = spans[key]
                self.assertTrue(start < left < right < hi < end)
            # Confirmation can follow the next client's finish. It bounds
            # the observation interval and does not timestamp receipt.
            first, second = by_body(leg)
            left, right = spans["first_delivery"]
            self.assertTrue(first["marks_ns"]["finish"] < left < right < spans["delivered"][0])
            self.assertEqual(leg["elapsed_ns"], second["marks_ns"]["finish"])
            self.assertEqual(spans["delivered"][1], confirmation)
            marks = [leg["elapsed_ns"], *spans["delivered"], *spans["wait"], start, lo,
                     cost["isolation_start"], cost["isolation_listed"], cost["isolation_end"],
                     hi, end, spans["final_read"][0], leg["settled_row_ns"], spans["final_read"][1]]
            self.assertTrue(all(x < y for x, y in zip(marks, marks[1:])))
            self.assertEqual((leg["settled_row_ns"] - leg["elapsed_ns"], end - start, hi - lo,
                              cost["isolation_listed"] - cost["isolation_start"],
                              cost["isolation_end"] - cost["isolation_listed"]), expected)
        self.assertEqual(B["delivery_spans_ns"]["delivered"][1]
                         - A["delivery_spans_ns"]["delivered"][1], 6884320)


if __name__ == "__main__":
    unittest.main()
