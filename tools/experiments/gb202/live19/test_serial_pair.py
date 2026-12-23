"""Synthetic timestamps on independent client clocks. No service access."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from serial_pair import serial_pair_report
import test_cohort_overlap as fixtures
from test_pair_report import delivered_client
from test_decode_rate import metrics


class SerialPair(unittest.TestCase):
    def setUp(self):
        payloads = [b'{"n":1}', b'{"n":2}']
        profile = dict(mode="serial", offsets_ns=[0, 0], peak=1, running=0, waiting=0,
                       model_sha256="a" * 64, checks_sha256="5" * 64)
        self.args = dict(prepared=payloads, bind_body=fixtures.Overlap.bind,
                         profile_a=profile, profile_b=profile.copy())
        self.a, self.b = (fixtures.Overlap().plan(payloads, offset) for offset in (10, 20))
        for plan in self.a, self.b:
            plan[0].update(prompt_tokens=371, completion_tokens=192)
        self.ar = self.clients(self.a, 100, 8, 4)
        self.br = self.clients(self.b, 10**17, 12, 0)

    @staticmethod
    def clients(plan, origin, wait, pause):
        left = dict(delivered_client(origin, wait), **plan[0], cached_tokens=64)
        right = dict(delivered_client(left["finish_ns"] + pause, 18 - wait),
                     **plan[1], cached_tokens=0)
        return [left, right]

    def compare(self, **kw):
        return serial_pair_report(self.a, self.ar, self.b, self.br, **(self.args | kw))

    def test_group_decode_uses_both_deliveries(self):
        a = metrics(2, 472, 203, "0.5")
        b = metrics(2, 472, 203, "0.625")
        result = self.compare(engine_a=a, engine_b=b)
        self.assertEqual(result["a"]["decode_tokens_s"], 402)
        self.assertEqual(result["b"]["decode_tokens_s"], 321.6)
        self.assertNotIn("decode_tokens_s", self.compare()["b"])
        with self.assertRaises(ValueError):
            self.compare(engine_b=metrics(1, 371, 192, "0.4"))

    def test_position_and_boundaries(self):
        self.br.reverse()
        self.br[0]["finish_ns"] += 1
        inputs = self.a, self.ar, self.b, self.br, self.args
        before = deepcopy(inputs)
        result = self.compare()
        self.assertEqual(result["deltas"], [dict(first_ns=4, finish_ns=4),
                                            dict(first_ns=-4, finish_ns=-3)])
        self.assertEqual(result["body"]["deltas"], [dict(first_ns=0, finish_ns=0),
                                                    dict(first_ns=0, finish_ns=1)])
        self.assertEqual(result["body"]["cached_tokens"], (64, 0))
        self.assertEqual(result["a"]["clients"][0], dict(first_ns=14, finish_ns=25))
        self.assertEqual((result["a"]["pause_ns"], result["b"]["pause_ns"],
                          result["pause_delta_ns"]), (4, 0, -4))
        self.assertEqual(inputs, before)

    def test_wrong_size(self):
        self.a.pop()
        self.b.pop()
        self.ar.pop()
        self.br.pop()
        profile = dict(self.args["profile_a"], mode="single", offsets_ns=[0])
        with self.assertRaisesRegex(ValueError, "two planned"):
            self.compare(prepared=self.args["prepared"][:1], profile_a=profile, profile_b=profile)

    def test_overlap_before_body(self):
        self.ar = self.clients(self.a, 100, 8, -1)
        self.assertLess(self.ar[0]["eof_ns"], self.ar[1]["body_ns"])
        with self.assertRaisesRegex(ValueError, "plan order"):
            self.compare()

    def test_chronological_order_must_match_plan(self):
        self.br = self.clients(self.b[::-1], 100, 8, 0)
        self.br[0]["cached_tokens"], self.br[1]["cached_tokens"] = 0, 64
        with self.assertRaisesRegex(ValueError, "plan order"):
            self.compare()

    def test_reject_wrong_profile_cache_and_stream(self):
        with self.assertRaises(ValueError):
            self.compare(profile_a=None, profile_b=None)
        with self.assertRaises(ValueError):
            self.compare(profile_b=dict(self.args["profile_b"], checks_sha256="c" * 64))
        del self.br[0]["cached_tokens"]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.compare()
        self.compare(hits_b=64)
        with self.assertRaisesRegex(ValueError, "cache mismatch"):
            self.compare(hits_b=63)
        self.br[0]["chunk_ns"] = []
        with self.assertRaisesRegex(ValueError, "incomplete stream"):
            self.compare(hits_b=64)


if __name__ == "__main__":
    unittest.main()
