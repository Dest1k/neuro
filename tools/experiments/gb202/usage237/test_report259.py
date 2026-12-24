# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report259


def stream(body, head=10, last=30, count=64):
    visible = [body+head, body+last]
    return dict(rid="do-not-export", prompt_tokens=371, completion_tokens=192,
                start_ns=body-3, body_ns=body, content_first_ns=visible[0],
                content_last_ns=visible[-1], chunk_ns=visible, usage_ns=body+50,
                done_ns=body+60, finish_ns=body+70,
                usage_samples=[[body+1, 0], [body+head, count], [body+last, 192]])


class Report(unittest.TestCase):
    def setUp(self):
        self.a = [stream(100), stream(112)]
        self.b = [stream(10000, 13, 26), stream(10012, 12, 35, 96)]

    def test_signed_step_cost_and_grouped_delay(self):
        out = report259.metrics(self.a, self.b)
        self.assertNotIn("do-not-export", json.dumps(out))
        self.assertEqual(out["B"][1]["max_increment"], 96)
        self.assertEqual(out["B"][0]["first_content_ns"], 16)
        self.assertEqual(out["B"][0]["body_to_content_ns"], 13)
        first = out["progress_b_minus_a"][0]
        self.assertEqual(first["max_lag_ns"], 3)
        self.assertEqual(first["max_lead_ns"], 4)
        self.assertEqual(first["longest_strictly_late_run"], (1, 64, 192))
        signed = out["signed_area_ns"]
        self.assertEqual(signed["denominator"], 192)
        self.assertEqual(signed["total_numerators"], [3*64-4*128, 2*64-18*32+5*96])
        self.assertEqual([sum(row) for row in signed["phase_numerators"]], signed["total_numerators"])

    def test_missing_counter_retains_text_and_other_client(self):
        for key in ("unobserved", "partial", "final_only"):
            with self.subTest(key=key):
                self.b[0] = stream(10000)
                if key == "unobserved":
                    del self.b[0]["usage_samples"]
                elif key == "partial":
                    self.b[0]["usage_samples"][1][1] = None
                else:
                    for sample in self.b[0]["usage_samples"]:
                        sample[1] = None
                out = report259.metrics(self.a, self.b)
                self.assertEqual(out["B"][0]["mode"], key)
                self.assertEqual(out["B"][0]["longest_gap_ns"], 20)
                self.assertIsNone(out["progress_b_minus_a"][0])
                self.assertIsNotNone(out["progress_b_minus_a"][1])
                self.assertIsNone(out["signed_area_ns"])

    def test_counters_at_same_stamp_preserve_groups(self):
        self.a[0] = stream(100, 10, 10)
        out = report259.metrics(self.a, self.b)
        self.assertEqual(out["A"][0]["increments"], 2)
        del self.a[0]["usage_samples"][1]
        with self.assertRaises(ValueError):
            report259.metrics(self.a, self.b)

    def test_different_epochs_and_terminal_time_do_not_bias_delays(self):
        out = report259.metrics(self.a, [stream(100000), stream(100012)])
        self.assertEqual(out["signed_area_ns"]["total_numerators"], [0, 0])
        self.b[0]["usage_samples"][-1][1] = 191
        self.assertEqual(report259.metrics(self.a, self.b)["B"][0]["mode"], "partial")

    def test_corrupt_rows_or_unordered_clients(self):
        for change in (dict(usage_samples=[[10013, 20], [10026, 19]]),
                       dict(usage_samples=[[10013, 1], [10051, 192]]),
                       dict(content_first_ns=10012), dict(done_ns=10049)):
            with self.assertRaises(ValueError):
                report259.metrics(self.a, [dict(self.b[0], **change), self.b[1]])
        with self.assertRaises(ValueError):
            report259.metrics(self.a[::-1], self.b)

    def test_from_closed_synthetic_reverse_pair(self):
        from test_reverse259 import _archive, _pair
        with _archive(_pair()):
            data = report259.report(".")
        self.assertEqual(data["order"], "BA")
        self.assertEqual(data["signed_area_ns"]["total_numerators"], [0, 0])
        self.assertEqual(data["text_silence"]["A"]["body_gap_ns"], 1)
        self.assertNotIn("rid", json.dumps(data))
