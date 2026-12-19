"""Reproduce the observed deltas, including the complete rejected exchange."""

import json
import unittest

from tools.clock_postpath57 import RESERVE, breakdown, compare, read_pair, report


def probes():
    return json.loads(RESERVE.read_text(encoding="utf-8"))["probes"]


class PostPath57(unittest.TestCase):
    def test_intervals_sum_without_double_counting_dns(self):
        result = report()
        a, b = result["publiclive54"]
        for r in (a, b):
            self.assertLess(r["dns_ns"], r["frame_to_send_call_ns"])
            self.assertEqual(
                r["frame_to_send_call_ns"]
                + r["send_call_ns"]
                + r["sent_to_reply_ns"]
                + r["validate_ns"]
                + r["other_inside_bridge_ns"]
                + r["outside_bridge_ns"],
                r["rtt_ns"],
            )
        self.assertEqual(
            [a["other_inside_bridge_ns"], b["other_inside_bridge_ns"]],
            [71598726, 20095902],
        )
        self.assertEqual(
            [a["read_after_kernel_ns"], b["read_after_kernel_ns"]], [120696, 91566]
        )

    def test_historical_first_and_second_including_failures(self):
        rows = [r for pair in report()["historical_controls"].values() for r in pair]
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            [r["failed"] for r in rows if r["failed"]], ["rtt|upper_ok", "upper_ok"]
        )
        self.assertEqual(
            max(r["frame_to_send_call_ns"] + r["send_call_ns"] for r in rows), 98518100
        )

    def test_independent_local_origins_and_nesting(self):
        row = read_pair()[0]
        shifted = {
            k: v + 2000 if k.endswith("_ticks") and v else v for k, v in row.items()
        }
        self.assertEqual(breakdown(shifted), breakdown(row))
        with self.assertRaises(ValueError):
            breakdown(dict(row, bridge_reply_first_ns=row["bridge_frame_begin_ns"] + 1))

    def test_rejected_exchange_preserved(self):
        r = compare(probes())
        self.assertEqual([x["failed"] for x in r["both"]], [[], ["rtt", "upper_ok"]])
        self.assertEqual(r["both"][1]["total_ns"], 76503648)
        self.assertEqual(r["both"][1]["before_source_ns"], 239507738)
        self.assertEqual(r["delta_t2_t1_ns"], 285229765)
        self.assertEqual(r["delta_t3_t4_ns"], 77695165)
        self.assertEqual(r["delta_rtt_ns"], 207521186)
        self.assertEqual(r["upper_if_only_rtt_excess_saved_before_t2_ns"], 1163004090)
        self.assertEqual(r["rtt_if_upper_excess_saved_before_t2_ns"], 296995910)

    def test_missing_probe_bad_stamp_or_substituted_read_time(self):
        with self.assertRaises(ValueError):
            compare(probes()[:1])
        for kind in ("stamp", "read", "verdict"):
            pair = probes()
            if kind == "stamp":
                pair[1]["checks"]["kernel_stamp"] = False
            elif kind == "read":
                pair[1]["rtt_ns"] = pair[1]["sample_ns"]
            else:
                pair[1]["accepted"] = True
            with self.assertRaises(ValueError):
                compare(pair)
