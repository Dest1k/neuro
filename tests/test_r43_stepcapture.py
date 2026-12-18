"""Offline STEPCAPTURE1 regression checks, also usable without the r43 tree."""

import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from statistics import median
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import bench_r43_stepcapture as bench
import replay_r43_stepcapture as capture


class StepCaptureTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "reports/r43-stepcapture-20261219.json").read_bytes())
        self.engine = self.data["engine"]
        self.front = self.data["processor"]

    def test_original_scenarios_preserved(self):
        # The old observer reported F for FINAL_ONLY without distinguishing suppression.
        self.assertEqual(self.data["paired_transitions"], 38)
        self.assertEqual(self.front["final_only"]["event"], "suppressed")
        self.front["final_only"]["event"] = "group"
        del self.data["rejected_on_arrival"]
        for key in ("unmapped_held", "unmapped_drop", "unmapped_gone", "unmapped_live"):
            del self.engine[key]
        self.data["paired_transitions"] = 33
        raw = (json.dumps(self.data, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "062f4846b4a6ddd5b1906553df55047aace7d57eb1ff76a5be5cece4dbd70a14",
        )

    def test_two_cuts_and_original_failure(self):
        e, f = self.engine["both"], self.front["both"]
        self.assertEqual((e["m"], e["s"], f["seen"], f["f"]), (6, 4, 4, 2))
        self.assertEqual((f["original"], f["final"], f["matched"]), ("length", "stop", True))
        self.assertFalse(self.front["eos"]["matched"])
        self.assertTrue(self.front["same_stop"]["matched"])
        self.assertEqual(self.engine["masked_error"]["returned_width"], 6)
        self.assertIsNone(self.engine["masked_error"]["s"])
        masked = self.front["masked_error"]
        self.assertEqual(
            (masked["original"], masked["final"], masked["event"]),
            ("error", "stop", "source_error"),
        )

    def test_missing_index_does_not_preempt_scheduler(self):
        plan = NS(num_scheduled_tokens={"synthetic": 1})
        runner = NS(sampled_token_ids=[[1]], req_id_to_index={}, num_nans_in_logits={})
        effects = []

        def update(*_):
            effects.append("drained")
            return {}

        scheduler = NS(requests={}, update_from_output=update)
        log = []
        self.assertEqual(capture.engine(log, 1, scheduler, plan, runner), {})
        self.assertEqual(effects, ["drained"])
        self.assertEqual((log[0].event, log[0].m, log[0].ns), ("absent_request", None, None))
        for name, why in [
            ("gone", "absent_request"),
            ("held", "finished"),
            ("drop", "stale_drop"),
            ("live", "exception"),
        ]:
            row = self.engine["unmapped_" + name]
            self.assertEqual(
                (row["event"], row["m"], row["s"], row["marked"]), (why, None, None, False)
            )

    def test_queue_rejection_and_late_failure(self):
        # The immediate error path does not run make_request_output.
        out = NS(
            request_id="synthetic",
            new_token_ids=[],
            finish_reason=None,
            error=RuntimeError(),
            num_nans_in_logits=0,
        )
        state = NS(pending=("previous",))
        proc = NS(
            request_states={out.request_id: state}, process_outputs=lambda _: NS(reqs_to_abort=[])
        )
        log = []
        with patch.object(capture.b, "Finish", NS(ERROR="error", ABORT="abort"), create=True):
            capture.processor(log, 1, proc, [out])
        self.assertIsNone(state.pending)
        self.assertEqual((log[0].event, log[0].f, log[0].ns), ("source_error", None, None))
        rejected = self.data["rejected_on_arrival"]
        self.assertEqual(
            (rejected["event"], rejected["f"], rejected["marked"]), ("source_error", None, False)
        )
        for key in ("early", "late", "interrupted", "missing"):
            self.assertIsNone(self.front[key]["f"])
            self.assertFalse(self.front[key]["marked"])
        self.assertIsNone(self.engine["engine_throw"]["s"])
        self.assertEqual(self.data["clock_reads"], 50)
        self.assertEqual(
            [sum(row["marked"] for row in rows.values()) for rows in (self.engine, self.front)],
            [26, 22],
        )

    def test_nan_values_can_carry_over(self):
        rows = [self.engine[f"carry_{i}"] for i in range(1, 7)]
        self.assertEqual([r["nan_input"] for r in rows], [7, None, None, 0, 3, None])
        self.assertEqual([r["nan_output"] for r in rows], [None, 7, 7, 0, 3, 3])
        self.assertEqual([r["nan_source"] for r in rows[1:4]], ["no_map", "absent", "present"])
        for key in ("no_map", "absent_key"):
            self.assertIsNone(self.engine[key]["nan_input"])
            self.assertEqual(self.engine[key]["nan_output"], 0)

    def test_cost_per_call_uses_pairs(self):
        data = json.loads((ROOT / "reports/r43-stepcapture-cost-20261219.json").read_bytes())
        stats = bench.summary(data)
        self.assertEqual((len(stats), data["block"], data["warm_pairs"]), (10, 256, 6))
        for name, rows in data["profiles"].items():
            self.assertEqual([o for o, _, _ in rows], ["AB", "BA"] * 24)
            paired = median((b - a) / 256 for _, a, b in rows)
            self.assertEqual(stats[name]["paired_median_ns"], round(paired, 1))
        sample = {
            "block": 2,
            "profiles": {"test": [["AB", 100, 80], ["BA", 1000, 1010], ["AB", 90, 130]]},
        }
        control = bench.summary(sample)["test"]
        self.assertEqual((control["negative_pairs"], control["paired_median_ns"]), (1, 5))


if __name__ == "__main__":
    unittest.main()
