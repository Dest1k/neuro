"""Reproducible closed A27/B26 timing decomposition, with synthetic validation."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gap122 import decompose

A27 = {
    "client_ns": [
        {"content_first": 1048738026, "content_last": 1918712106},
        {"content_first": 1551476075, "content_last": 1936527435},
    ],
    "parallel": {"marks_ns": [
        {"start": 0, "body": 183023064, "content_first": 1048738026},
        {"start": 2919820, "body": 371604386, "content_first": 1554395895},
    ]},
    "engine": {"decode_intervals_per_second": 302.6415032938466,
               "seconds": {"request_prefill_time": 1.29733452003,
                           "request_decode_time": 1.26221947698,
                           "time_to_first_token": 1.944748878479,
                           "e2e_request_latency": 3.20380568504}},
}

B26 = {
    "client_ns": [
        {"content_first": 993461308, "content_last": 2120212283},
        {"content_first": 1746441264, "content_last": 2141115659},
    ],
    "parallel": {"marks_ns": [
        {"start": 0, "body": 198195732, "content_first": 993461308},
        {"start": 193348, "body": 399724934, "content_first": 1746634612},
    ]},
    "engine": {"decode_intervals_per_second": 250.28603861298998,
               "seconds": {"request_prefill_time": 1.48146937805,
                           "request_decode_time": 1.52625373,
                           "time_to_first_token": 2.044819116592,
                           "e2e_request_latency": 3.56906199455}},
}


class Gap122Tests(unittest.TestCase):
    def setUp(self):
        self.result = decompose(A27, B26)

    def test_start_body_and_first_content_are_separate(self):
        self.assertEqual(self.result["second_start_ns"]["delta"], -2_726_472)
        self.assertEqual(self.result["second_body_gap_ns"], {
            "a": 188_581_322, "b": 201_529_202, "delta": 12_947_880})
        self.assertEqual(self.result["first_after_second_body_ns"], {
            "a": 677_133_640, "b": 593_736_374, "delta": -83_397_266})
        self.assertEqual(self.result["common_second_content_first_ns"]["delta"],
                         192_238_717)

    def test_start_shift_reconciles_common_and_client_relative_marks(self):
        common = self.result["common_second_content_first_ns"]["delta"]
        own = self.result["client_content_first_ns"]["delta"][1]
        start = self.result["second_start_ns"]["delta"]
        self.assertEqual(common - start, own)
        self.assertEqual(own, 194_965_189)

    def test_later_generation_and_engine_deltas(self):
        self.assertEqual(self.result["client_first_to_last_ns"]["delta"],
                         [256_776_895, 9_623_035])
        self.assertAlmostEqual(self.result["engine_prefill_ms"]["delta"],
                               184.13485802, places=8)
        self.assertAlmostEqual(self.result["engine_decode_ms"]["delta"],
                               264.03425302, places=8)
        self.assertAlmostEqual(self.result["engine_ttft_ms"]["delta"],
                               100.070238113, places=8)
        self.assertAlmostEqual(self.result["decode_intervals_per_second"]["delta"],
                               -52.35546468085661, places=12)

    def test_two_client_positions_and_numeric_fields_are_required(self):
        for change in ("marks", "clients", "engine"):
            with self.subTest(change=change):
                a, b = dict(A27), dict(B26)
                if change == "marks":
                    a["parallel"] = {"marks_ns": A27["parallel"]["marks_ns"][:1]}
                elif change == "clients":
                    a["client_ns"] = A27["client_ns"][:1]
                else:
                    b["engine"] = {}
                with self.assertRaises((KeyError, ValueError, TypeError)):
                    decompose(a, b)


if __name__ == "__main__":
    unittest.main()
