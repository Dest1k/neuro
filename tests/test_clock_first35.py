"""Recompute the first pair and its stage boundaries offline, without granting access."""

import csv
import unittest
from pathlib import Path

from tools.clock_edge33 import MARKS, split_ticks

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = [
    "start",
    "tcp_begin",
    "tcp_end",
    "connect_begin",
    "connect_written",
    "connect_ready",
    "frame_begin",
    "frame_end",
    "reply_first",
    "reply_end",
    "eof",
]


def read_pair(name):
    with (ROOT / "docs" / f"gb202-clock{name}-20261219.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        return [
            {k: int(v) if v and k != "failed" else v for k, v in row.items()}
            for row in csv.DictReader(stream)
        ]


def stages(row):
    return split_ticks({k: row[k + "_ticks"] for k in MARKS})


class ClockFirst(unittest.TestCase):
    def test_preflight_once(self):
        code = (ROOT / "tools" / "clock_first35.ps1").read_text("ascii")
        self.assertEqual(code.count("GetHostAddressesAsync('ntp.ubuntu.com')"), 1)
        self.assertIn(".Wait((Time-Left $clock35))", code)
        self.assertIn("$query35.Result -notcontains $addr", code)
        self.assertIn("$clock35.ElapsedMilliseconds -ge 1200L", code)
        self.assertNotRegex(
            code, r"(?i)\$(?:started|last|seen|budget|expected)\b|\.Send\(|Sockets\."
        )
        first, second = read_pair("first35")
        self.assertEqual(first["preflight_dns_ticks"], 387284)
        self.assertEqual(first["warm_checked_ticks"], 991151)
        self.assertEqual(second["preflight_dns_ticks"], "")
        self.assertEqual(second["warm_checked_ticks"], "")

    def test_two_overlapping_timelines(self):
        for i, row in enumerate(read_pair("first35")):
            b = {k: row[f"bridge_{k}_ns"] for k in BRIDGE}
            self.assertEqual(list(b.values()), sorted(b.values()))
            self.assertLessEqual(b["eof"] + row["queued_ns"], row["before_send_ns"])
            self.assertEqual(b["frame_end"] - b["frame_begin"], (26829, 18855)[i])
            self.assertEqual(
                b["reply_first"] - b["frame_end"], (287664388, 239242001)[i]
            )
            self.assertEqual(
                b["connect_ready"] - b["connect_begin"], (47066066, 39562767)[i]
            )
            self.assertLessEqual(row["read_ticks"], row["first_begin_ticks"])
            self.assertLessEqual(row["first_end_ticks"], row["frame_ticks"])
            wait = 100 * (row["first_end_ticks"] - row["first_begin_ticks"])
            self.assertEqual(wait, (40190700, 7954300)[i])
            spans = stages(row)
            self.assertLessEqual(wait, spans["frame"])
            self.assertEqual(sum(spans.values()), 100 * row["closed_ticks"])

    def test_full_bounds_and_pair(self):
        rows = read_pair("first35")
        self.assertEqual([r["sample"] for r in rows], [1, 2])
        for r in rows:
            self.assertEqual(
                (r["stratum"], r["valid"], r["accepted"], r["failed"]), (2, 1, 1, "")
            )
            self.assertLess(r["written_ticks"], 12_000_000)
            self.assertLess(r["before_send_ns"], 1_290_000_000)
            self.assertLess(r["age_ns"], 1_250_000_000)
            self.assertLess(r["sample_ns"], 1_300_000_000)
            self.assertEqual(460_000_000 - r["rtt_ns"], r["rtt_margin_ns"])
            self.assertGreaterEqual(r["rtt_margin_ns"], 0)
            root = r["root_delay_q16"] + 2 * r["root_dispersion_q16"]
            reserve = 3_000_000 + (root * 10**9 + 131071) // 131072
            self.assertEqual(reserve, r["reserve_ns"])
            self.assertEqual(r["t2_minus_t1_ns"] + reserve + 1, r["hi_ns"])
            self.assertEqual(
                r["hi_ns"] - r["lo_ns"],
                r["rtt_ns"] - r["server_span_ns"] + 2 * reserve + 1,
            )
            self.assertTrue(
                0
                < r["lo_ns"]
                <= r["center_low_ns"]
                <= r["center_high_ns"]
                <= r["hi_ns"]
                <= 10**9
            )
            self.assertEqual(10**9 - r["hi_ns"], r["upper_margin_ns"])
        self.assertEqual(min(r["upper_margin_ns"] for r in rows), 19_985_586)
        width = min(r["hi_ns"] for r in rows) - max(r["lo_ns"] for r in rows)
        self.assertEqual(width, 334_149_434)
        self.assertEqual((rows[1]["overlap_ns"], rows[1]["pair_accepted"]), (width, 1))

    def test_first_request_comparison(self):
        old, other = read_pair("warm34")
        new, _ = read_pair("first35")
        need = -old["upper_margin_ns"]
        self.assertEqual(need, 11_165_836)
        self.assertEqual(stages(old)["dns"] - stages(other)["dns"], 33_215_900)
        dns_saved = stages(old)["dns"] - stages(new)["dns"]
        self.assertEqual(dns_saved, 2_206_900)
        self.assertLess(dns_saved, need)
        self.assertEqual(100 * (old["sent_ticks"] - new["sent_ticks"]), 10_496_600)
        self.assertEqual(old["hi_ns"] - new["hi_ns"], 31_151_422)
        self.assertEqual(old["rtt_ns"] - new["rtt_ns"], 25_228_090)
