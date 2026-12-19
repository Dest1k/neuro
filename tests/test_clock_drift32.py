"""Interval and failure bookkeeping without clock or network dependencies."""

import csv
import unittest
from pathlib import Path

from tools.clock_drift32 import drift, summarize_pair


def row(t, lo, hi, age=0):
    return {
        "start_mono_ns": t,
        "path_checks": {"link": True},
        "audit": {
            "lo_ns": lo,
            "hi_ns": hi,
            "valid": True,
            "checks": {"source": True},
            "accepted": True,
            "age_ns": age,
        },
    }


class DriftTests(unittest.TestCase):
    def test_strict_overlap(self):
        for start in [19, 20, 21]:
            r = summarize_pair([row(0, 10, 20), row(10, start, 30)])
            self.assertEqual(r["passed"], start < 20)
            self.assertEqual(r["overlap_ns"], 20 - start)

    def test_asymmetric_path(self):
        first = [row(0, 500, 900)] * 2
        last = [row(60000, 550, 950)] * 2
        d = drift(first, last)
        self.assertEqual(d["comparisons"], 4)
        self.assertEqual(d["delta_ns"], [-350, 450])
        self.assertEqual(d["ppb"], [-5833334, 7500000])

    def test_measurement_span(self):
        first = [row(0, 100, 110, 10)] * 2
        last = [row(100, 140, 170, 50)] * 2
        d = drift(first, last)
        self.assertEqual(d["span_ns"], [90, 150])
        self.assertEqual(d["ppb"], [200000000, 777777778])
        with self.assertRaises(ValueError):
            drift(last, first)

    def test_negative_sign_and_rejected_observation(self):
        first = [row(0, 110, 120, 5), row(2, 120, 130, 5)]
        last = [row(100, 30, 40, 4), row(103, -30, 10, 5)]
        last[1]["audit"]["accepted"] = False
        last[1]["audit"]["checks"]["sign_known"] = False
        self.assertFalse(summarize_pair(last)["passed"])
        self.assertEqual(drift(first, last)["comparisons"], 4)
        self.assertEqual(drift(first, last)["delta_ns"], [-160, -70])
        self.assertEqual(drift(first, last)["ppb"], [-1666666667, -673076923])

    def test_timeout_and_missing_coverage(self):
        failed = row(100, None, None)
        failed.update(error="TimeoutError", stage="receive")
        failed["audit"].update(valid=False, accepted=False)
        first = [row(0, 200, 300)] * 2
        last = [row(80, 100, 200), failed]
        s = summarize_pair(last)
        self.assertIn((2, "receive/TimeoutError"), s["failed"])
        self.assertIsNone(s["overlap_ns"])
        self.assertEqual(drift(first, last)["comparisons"], 2)
        self.assertEqual(drift(first, last)["delta_ns"], [-200, 0])
        last[0]["path_checks"]["link"] = False
        self.assertEqual(drift(first, last)["comparisons"], 0)
        self.assertIsNone(drift(first, last)["ppb"])

    def test_no_partial_series_inferred(self):
        with self.assertRaises(ValueError):
            summarize_pair([row(0, 1, 2)])
        with self.assertRaises(ValueError):
            drift([], [])

    def test_keep_each_failure_even_if_names_match(self):
        left = row(0, 100, 200)
        left["audit"]["checks"]["sent"] = False
        left["audit"]["accepted"] = False
        left["path_checks"].update(sent=True, edge=False)
        failed = summarize_pair([left, row(5, 120, 210)])["failed"]
        self.assertIn((1, "probe.sent"), failed)
        self.assertIn((1, "path.edge"), failed)
        self.assertNotIn((1, "path.sent"), failed)

    def test_recorded_series(self):
        path = (
            Path(__file__).resolve().parents[1] / "docs/gb202-clockdrift32-20261219.csv"
        )
        phases = [[] for _ in range(4)]
        with path.open(encoding="utf-8", newline="") as src:
            for data in csv.DictReader(src):
                phase = phases[int(data["phase"])]
                self.assertEqual(len(phase) + 1, int(data["number"]))
                values = {
                    k: int(v) for k, v in data.items() if v and v.lstrip("-").isdigit()
                }
                r = row(
                    values["start_mono_ns"],
                    values["lo_ns"],
                    values["hi_ns"],
                    values["age_ns"],
                )
                a = r["audit"]
                error = (
                    (values["root_delay_65536"] + 2 * values["root_disp_65536"]) * 10**9
                    + 131071
                ) // 131072
                self.assertEqual(values["source_error_ns"], error)
                self.assertEqual(values["reserve_ns"], error + 3_000_000)
                width = (
                    values["rtt_ns"]
                    - values["server_span_ns"]
                    + 1
                    + 2 * values["reserve_ns"]
                )
                self.assertEqual(values["hi_ns"] - values["lo_ns"], width)
                self.assertEqual(values["uncertainty_ns"], (width + 1) // 2)
                self.assertEqual(
                    values["center_low_ns"] - a["lo_ns"], values["slack_ns"] // 2
                )
                a["checks"] = {
                    "read_age": max(values["age_ns"], values["sample_ns"])
                    < 1_300_000_000,
                    "rtt": values["rtt_ns"] <= 460_000_000,
                    "upper_ok": a["hi_ns"] <= 10**9,
                }
                r["path_checks"] = {
                    "bridge": values["bridge_ns"] < 1_300_000_000,
                    "edge": values["edge_ms"] < 1200,
                }
                for key, checks in (
                    ("failed_probe", a["checks"]),
                    ("failed_path", r["path_checks"]),
                ):
                    self.assertEqual(
                        data[key], "|".join(k for k, v in checks.items() if not v)
                    )
                a["valid"] = a["checks"]["read_age"] and a["checks"]["rtt"]
                a["accepted"] = (
                    a["valid"]
                    and 0
                    < a["lo_ns"]
                    <= values["center_low_ns"]
                    <= values["center_high_ns"]
                    <= a["hi_ns"]
                    <= 10**9
                )
                self.assertEqual(a["valid"], values["valid"])
                self.assertEqual(a["accepted"], values["accepted"])
                phase.append(r)
                if len(phase) == 2:
                    result = summarize_pair(phase)
                    self.assertEqual(result["overlap_ns"], values["overlap_ns"])
                    self.assertEqual(result["passed"], values["pair_ok"])
        self.assertEqual(
            [summarize_pair(p)["passed"] for p in phases], [True, True, True, False]
        )
        recent = drift(phases[1], phases[3])
        self.assertEqual(recent["comparisons"], 2)
        self.assertEqual(recent["delta_ns"], [-437800339, 436457216])
        self.assertEqual(drift(phases[0], phases[3])["ppb"], [-50548, 64036])
