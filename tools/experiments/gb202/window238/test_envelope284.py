# SPDX-License-Identifier: MIT
"""Cross-check the paired summary without assuming thread order."""
import json
from pathlib import Path
import unittest

if __package__:
    from .envelope import envelope
else:
    from envelope import envelope


def observations(name):
    return json.loads(Path(__file__).with_name(name + "-relative.json").read_bytes())


class Envelopes(unittest.TestCase):
    def test_orders(self):
        data = observations("clients283")
        results = []
        columns = ("start", "body", "content_first", "content_last", "finish")
        for key, order in (("B53", (1, 0)), ("A44", (0, 1))):
            sample = data[key]
            rows = tuple(tuple(c["marks_ns"][k] for k in columns) for c in sample["clients"])
            measured = envelope(rows)
            self.assertEqual(measured["body_order"], order)
            self.assertEqual(measured["finishers"], (order[-1],))
            self.assertEqual(measured["content_overlap"], sample["overlap_ns"]["content"])
            self.assertEqual(measured["wall"], sample["elapsed_ns"])
            self.assertEqual(measured["parts"], tuple(sample["phases_ns"].values()))
            self.assertEqual(sum(measured["parts"]), measured["wall"])
            self.assertEqual(envelope(rows[::-1])["parts"], measured["parts"])
            results.append(measured["parts"])
        delta = tuple(b-a for b, a in zip(*results))
        self.assertEqual(delta, (141626370,118244331,49119664,23242754,342721))
        self.assertEqual(sum(delta), 332575840)

    def test_cannot_infer_last_body_path(self):
        first = (0, 2, 4, 6, 9)
        for other in (first, (0, 2, 4, 6, 10), (1, 3, 5, 6, 7)):
            self.assertIsNone(envelope((first, other))["parts"])
        self.assertIsNone(envelope((first, first))["body_order"])
        tied = envelope((first, (1,3,7,9,9)))
        self.assertEqual(tied["finishers"], (0,1))
        self.assertEqual(tied["content_overlap"], 0)
        self.assertEqual(tied["parts"], (2,1,4,2,0))

    def test_strict_inputs(self):
        good = (0, 1, 3, 5, 7)
        for bad in (None, (), (good,), [good,good], (good,list(good)), (good,good+(8,)),
                    (good,(True,1,1,1,1)), (good,(0,1,3,2,5)), (good,(0,1,3,5,1<<63))):
            with self.assertRaises(ValueError) as err:
                envelope(bad)
            self.assertEqual(err.exception.args, ())


class Interval283(unittest.TestCase):
    def test_open_wait_and_recovery(self):
        d = observations("interval283")
        self.assertEqual(d["order"], "BA")
        self.assertEqual(len(d["checks"]), 9)
        self.assertTrue(all(v is True for v in d["checks"].values()))
        a = d["A44"]
        self.assertEqual(a["open_delta"], dict(admitted=4, completed=3, active=1, unknown=0))
        self.assertEqual(a["drain"]["completed_to_drain"], 1)
        self.assertEqual(a["drain"]["active_at_cut"], 1)
        t = a["interval_ns"]
        self.assertEqual(t["remaining_ns"], 120422376093)
        self.assertEqual(t["open_read_to_calendar_ns"] - t["remaining_ns"], 3382079394)
        self.assertEqual(t["calendar_margin_ns"], 3382079394)
        self.assertEqual(t["cut_margin_ns"], 20387155552)
        self.assertEqual(d["B53"]["interval_ns"]["remaining_ns"], 0)
        for leg in (a, d["B53"]):
            s = leg["interval_ns"]
            self.assertTrue(s["cut_margin_ns"] > s["calendar_margin_ns"] >= 0)
            self.assertTrue(leg["armed_before_cut"] and leg["protections"] and leg["return_ok"])
            self.assertTrue(leg["retired"])
            self.assertEqual(leg["guard_post"], "observed")
            self.assertEqual(leg["drain"]["active_drained"], 0)
            self.assertEqual(leg["drain"]["unknown_growth"], 0)
            marks = leg["from_cut_ns"]
            self.assertTrue(marks["armed"] < 0 < marks["access"] < marks["restored"] < marks["guard-post"])
            self.assertEqual(leg["access_http"], [200,200,401])
            self.assertEqual(leg["verifier_http"], [200,200,401])
            self.assertEqual(leg["stock_contexts"], 4)

    def test_engine_aggregate(self):
        d = observations("interval283")
        for name, expected in (("B53",278.218602), ("A44",305.593032)):
            x = d[name]
            self.assertEqual((x["generation_tokens"], x["requests"]), (384,2))
            self.assertAlmostEqual(382 / x["decode_request_seconds_sum"], expected, places=6)
