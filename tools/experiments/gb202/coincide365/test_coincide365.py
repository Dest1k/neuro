# SPDX-License-Identifier: MIT
"""CPU classification tests over the pinned kernels359 implementation."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from coincide365 import classify_summary

KERNELS_COMMIT = "09cef76"
KERNELS_PATH = "tools/experiments/gb202/decode359/kernels359.py"
KERNELS_SHA256 = "acddf2b3757bc1c1d852917e831ac5e67cb824d84a9abef2cc73519fa93bcfb7"
CLOCK = "boot:monotonic"
DECODE = "decode-epoch-1"
TRACE = "trace-1"


def decode(a, b):
    return "decode", "proc1:ctx2", a, b


def kraken(a, b):
    return "kraken", "proc3:ctx4", a, b


def trace(*events, coverage_ns=(0, 100), error_ns=0):
    return {str(i): dict(uuid=f"GPU-{i+1:032x}", clock_id=CLOCK,
                         decode_context="proc1:ctx2", kraken_context="proc3:ctx4",
                         coverage_ns=coverage_ns, error_ns=error_ns, lost=0,
                         events=list(events)) for i in range(4)}


class Coincide365Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = subprocess.check_output(["git", "-C", str(REPO), "show",
                                       f"{KERNELS_COMMIT}:{KERNELS_PATH}"])
        if sha256(raw).hexdigest() != KERNELS_SHA256:
            raise RuntimeError("unexpected kernels359 source")
        cls.kernels = type(sys)("pinned_kernels359")
        exec(compile(raw, "pinned_kernels359.py", "exec"), vars(cls.kernels))

    def summarize(self, cards, decode_ns=(0, 100), error_ns=0):
        return self.kernels.summarize(cards, decode_ns=decode_ns,
                                      decode_error_ns=error_ns, clock_id=CLOCK)

    def classify(self, summary, **overrides):
        kwargs = dict(decode_id=DECODE, trace_id=TRACE, clock_id=CLOCK)
        kwargs.update(overrides)
        return classify_summary(summary, **kwargs)

    def sm_evidence(self, overlap=5):
        return {str(i): dict(sm_overlap_ns=overlap,
                             kernel_ids=("engine-kernel", "mining-kernel"),
                             decode_id=DECODE, trace_id=TRACE, clock_id=CLOCK)
                for i in range(4)}

    def test_per_rank_positive_does_not_imply_joint_overlap(self):
        cards = trace(decode(0, 100))
        for rank, card in cards.items():
            start = int(rank) * 10
            card["events"].append(kraken(start, start + 5))
        result = self.classify(self.summarize(cards))
        self.assertEqual({row["status"] for row in result["per_gpu"].values()}, {"overlap"})
        self.assertEqual({row["lower_ns"] for row in result["per_gpu"].values()}, {5})
        self.assertEqual(result["joint"]["status"], "no-overlap")
        self.assertEqual(result["hardware"], "unknown")
        self.assertTrue(all(row["hardware"] == "unknown"
                            for row in result["per_gpu"].values()))

    def test_joint_overlap_still_needs_sm_witness(self):
        summary = self.summarize(trace(decode(0, 100), kraken(10, 15)))
        result = self.classify(summary)
        self.assertEqual(result["joint"]["status"], "overlap")
        self.assertEqual(result["hardware"], "unknown")
        result = self.classify(summary, hardware_evidence=self.sm_evidence())
        self.assertEqual(result["hardware"], "confirmed")
        self.assertEqual({row["hardware"] for row in result["per_gpu"].values()},
                         {"confirmed"})

    def test_different_decode_or_trace_is_unknown_not_composable(self):
        summary = self.summarize(trace(decode(0, 100), kraken(10, 15)))
        for observed in (dict(decode_id="other"), dict(trace_id="other")):
            with self.subTest(observed=observed):
                result = self.classify(summary, observed=observed)
                self.assertEqual(result["reason"], "identity-or-clock")
                self.assertTrue(all(row["status"] == "unknown"
                                    for row in result["per_gpu"].values()))
                self.assertEqual(result["joint"]["status"], "unknown")
                self.assertEqual(result["hardware"], "unknown")

    def test_incompatible_clock_is_unknown(self):
        summary = self.summarize(trace(decode(0, 100), kraken(10, 15)))
        result = self.classify(summary, observed=dict(clock_id="other-clock"))
        self.assertEqual(result["reason"], "identity-or-clock")
        self.assertEqual(result["joint"]["status"], "unknown")
        self.assertEqual(result["hardware"], "unknown")

    def test_touching_and_uncertain_intervals_are_distinct(self):
        exact = self.summarize(trace(decode(5, 15), kraken(15, 25), coverage_ns=(0, 30)),
                               decode_ns=(5, 25))
        result = self.classify(exact)
        self.assertEqual(result["joint"]["status"], "no-overlap")

        uncertain = self.summarize(trace(decode(5, 15), kraken(15, 25),
                                         coverage_ns=(0, 30), error_ns=1),
                                   decode_ns=(5, 25))
        result = self.classify(uncertain)
        self.assertEqual(result["joint"]["status"], "unknown")
        self.assertGreater(result["joint"]["upper_ns"], 0)

    def test_missing_rank_means_unknown_not_empty_joint_proof(self):
        cards = trace(decode(0, 100), kraken(10, 15))
        del cards["3"]
        result = self.classify(self.summarize(cards))
        self.assertEqual(result["per_gpu"]["3"]["status"], "unknown")
        self.assertEqual(result["joint"]["status"], "unknown")
        self.assertEqual(result["hardware"], "unknown")

    def test_overlap_does_not_create_pool_acceptance(self):
        result = self.classify(self.summarize(trace(decode(0, 100), kraken(10, 15))))
        self.assertEqual(result["joint"]["status"], "overlap")
        self.assertIsNone(result["pool_accepted_work"])

    def test_incomplete_sm_evidence_cannot_confirm_hardware(self):
        summary = self.summarize(trace(decode(0, 100), kraken(10, 15)))
        evidence = self.sm_evidence()
        del evidence["2"]
        result = self.classify(summary, hardware_evidence=evidence)
        self.assertEqual(result["hardware"], "unknown")
        evidence = self.sm_evidence()
        evidence["1"]["sm_overlap_ns"] = 0
        result = self.classify(summary, hardware_evidence=evidence)
        self.assertEqual(result["hardware"], "unknown")

    def test_report_reuses_kernels359_and_separates_outcomes(self):
        report = json.loads((REPO / "reports" / "coincide365-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "coincide365.v1")
        self.assertEqual(report["task_id"], "NEURO-COINCIDE365-20261224")
        self.assertEqual(report["kernels359_sha256"], KERNELS_SHA256)
        self.assertTrue(report["calculator_reused"])
        self.assertFalse(report["duplicate_calculator"])
        self.assertTrue(report["per_gpu_and_joint_are_distinct"])
        self.assertTrue(report["hardware_unknown_without_sm_witness"])
        self.assertFalse(report["hardware_used"])
        self.assertEqual(report["accepted_c_min_free_mib"], 4547)


if __name__ == "__main__":
    unittest.main()
