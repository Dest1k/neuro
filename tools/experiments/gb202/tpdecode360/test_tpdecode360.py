# SPDX-License-Identifier: MIT
"""CPU contracts for DeepSeek-priority duty cycles and grouped acceptance."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from tpdecode360 import DutyController, evaluate_group, overlap_proof


class DutyControllerTests(unittest.TestCase):
    def test_demand_blocks_new_work_but_protects_inflight_delivery(self):
        controller = DutyController(("0", "1"), reserve_mib=10)
        self.assertEqual(controller.start("0", 0, required_mib=20, free_mib=30), "started")
        controller.demand()
        self.assertEqual(controller.start("1", 1, required_mib=1, free_mib=100),
                         "deepseek-priority")
        self.assertEqual(controller.complete("0", 2, accepted_work=7), "completed")
        self.assertEqual(controller.accepted_work, 7)
        self.assertFalse(controller.clear(lambda: False))
        self.assertEqual(controller.start("1", 3, required_mib=1, free_mib=100),
                         "deepseek-priority")
        self.assertTrue(controller.clear(lambda: True))
        self.assertEqual(controller.start("1", 4, required_mib=1, free_mib=100), "started")

    def test_memory_and_single_writer_fail_closed(self):
        controller = DutyController(("0",), reserve_mib=10)
        self.assertEqual(controller.start("0", 0, required_mib=21, free_mib=30), "memory")
        self.assertEqual(controller.start("0", 0, required_mib=20, free_mib=30), "started")
        self.assertEqual(controller.start("0", 1, required_mib=1, free_mib=100), "rank-busy")
        with self.assertRaises(KeyError):
            controller.complete("1", 2, accepted_work=1)
        self.assertEqual(controller.complete("0", 2, accepted_work=1), "completed")
        with self.assertRaises(KeyError):
            controller.complete("0", 2, accepted_work=1)
        self.assertEqual(controller.accepted_work, 1)


class OverlapTests(unittest.TestCase):
    def test_per_rank_overlap_is_required_not_request_correlation(self):
        records = {
            "0": {"engine": [(0, 10)], "mining": [(5, 15)]},
            "1": {"engine": [(0, 10)], "mining": [(10, 15)]},
        }
        proof = overlap_proof(("0", "1"), records, domain="test-clock")
        self.assertFalse(proof["accepted"])
        self.assertEqual(proof["overlap_ns"], {"0": 5, "1": 0})
        records["1"]["mining"] = [(9, 15)]
        proof = overlap_proof(("0", "1"), records, domain="test-clock")
        self.assertTrue(proof["accepted"])
        self.assertEqual(proof["overlap_ns"], {"0": 5, "1": 1})

    def test_missing_tp8_rank_or_invalid_interval_is_not_proof(self):
        proof = overlap_proof(tuple(map(str, range(8))), {"0": {"engine": [], "mining": []}},
                              domain="test-clock")
        self.assertFalse(proof["accepted"])
        self.assertEqual(proof["reason"], "rank-coverage")
        with self.assertRaises(ValueError):
            overlap_proof(("0",), {"0": {"engine": [(2, 2)], "mining": []}},
                          domain="test-clock")

    def test_merged_engine_intervals_do_not_double_count_overlap(self):
        proof = overlap_proof(
            ("0",), {"0": {"engine": [(0, 10), (5, 15)], "mining": [(0, 20)]}},
            domain="test-clock")
        self.assertTrue(proof["accepted"])
        self.assertEqual(proof["overlap_ns"], {"0": 15})


def stream(first=100, completion=1000, gaps=(10, 10, 10), groups=(16, 16, 16, 16),
           usage=64, errors=()):
    return dict(first_content_ns=first, completion_ns=completion,
                gaps_ns=list(gaps), group_lengths=list(groups),
                usage_output_tokens=usage, errors=list(errors))


class GroupAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.overlap = dict(accepted=True)
        self.baseline = [stream(), stream(first=110, completion=1010)]

    def evaluate(self, candidate, baseline=None, **kwargs):
        return evaluate_group(candidate, baseline or self.baseline, self.overlap,
                              tau_ns=5, min_samples=2, **kwargs)

    def test_baseline_and_exact_ratio_pass(self):
        result = self.evaluate(self.baseline)
        self.assertTrue(result["accepted"])
        exact = [stream(first=105, completion=1050, gaps=(10, 10, 10)),
                 stream(first=115, completion=1060)]
        result = self.evaluate(exact)
        self.assertTrue(result["accepted"])
        degraded = [stream(gaps=(10, 10, 11)), stream(gaps=(10, 10, 11))]
        result = self.evaluate(degraded)
        self.assertIn("cadence", result["reasons"])

    def test_latency_output_overlap_and_new_errors_are_independent_gates(self):
        result = self.evaluate([stream(first=116), stream(first=116)])
        self.assertIn("latency", result["reasons"])
        result = self.evaluate([stream(errors=("new",)), stream()])
        self.assertIn("new-errors", result["reasons"])
        result = evaluate_group(self.baseline, self.baseline, dict(accepted=False),
                                tau_ns=5, min_samples=2)
        self.assertIn("overlap", result["reasons"])
        high = [stream(groups=(50, 50), gaps=(10,), usage=100),
                stream(groups=(50, 50), gaps=(10,), usage=100)]
        short = [stream(groups=(49, 48), gaps=(10,), usage=97),
                 stream(groups=(49, 48), gaps=(10,), usage=97)]
        result = self.evaluate(short, baseline=high)
        self.assertTrue(result["accepted"])
        shorter = [stream(groups=(48, 48), gaps=(10,), usage=96),
                   stream(groups=(49, 48), gaps=(10,), usage=97)]
        result = self.evaluate(shorter, baseline=high)
        self.assertIn("output", result["reasons"])

    def test_each_stream_is_compared_with_its_own_baseline(self):
        baseline = [stream(groups=(16, 16), gaps=(10,), usage=32),
                    stream(groups=(16, 16), gaps=(100,), usage=32)]
        candidate = [stream(groups=(16, 16), gaps=(100,), usage=32),
                     stream(groups=(16, 16), gaps=(100,), usage=32)]
        result = self.evaluate(candidate, baseline=baseline)
        self.assertFalse(result["accepted"])
        self.assertIn("cadence", result["reasons"])
        result = self.evaluate(self.baseline[:1])
        self.assertIn("trace-mismatch", result["reasons"])

    def test_nonfinite_limits_are_rejected(self):
        for key in ("latency_limit", "cadence_limit", "output_min"):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self.evaluate(self.baseline, **{key: float("nan")})

    def test_small_block_cannot_accept_p99_claim(self):
        result = evaluate_group(self.baseline, self.baseline, self.overlap,
                                tau_ns=5, min_samples=30)
        self.assertFalse(result["accepted"])
        self.assertIn("sample-size", result["reasons"])

    def test_dspark_length_mismatch_or_unknown_cadence_is_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate([stream(usage=65), stream()])
        with self.assertRaises(ValueError):
            self.evaluate([stream(groups=(64,), gaps=(), usage=64), stream()])


class ReportTests(unittest.TestCase):
    def test_report_binds_architecture_and_evidence_boundaries(self):
        report = json.loads((REPO / "reports" / "tpdecode360-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "tpdecode360.v1")
        self.assertEqual(report["task_id"], "NEURO-TPDECODE360-20261224")
        self.assertFalse(report["hardware_used"])
        self.assertFalse(report["production_changed"])
        self.assertTrue(report["single_scheduler_not_four_engines"])
        self.assertEqual(report["evidence"]["accepted_c_min_free_mib"], 4547)
        self.assertEqual(report["evidence"]["original_c_snapshot_free_mib"], 144)
        self.assertFalse(report["evidence"]["ten_simultaneous_1m_performed"])
        self.assertTrue(report["evidence"]["live_vram_measurement_required"])
        self.assertTrue(report["evidence"]["resident_impossible_from_original_144_mib_claim_retracted"])
        self.assertTrue(report["per_rank_overlap_required"])
        self.assertFalse(report["mps_or_green_first_candidate"])
        self.assertTrue(report["individual_itl_not_fabricated"])
        self.assertTrue(report["external_admission_required"])


if __name__ == "__main__":
    unittest.main()
