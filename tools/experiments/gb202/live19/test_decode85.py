"""Offline tests for DECODE85 using the SHA-pinned anonymous input."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from decode85 import analyze_pairs


DATA = Path(__file__).resolve().parents[4] / "docs/gb202-decode85-input.json"


def document():
    return json.loads(DATA.read_text())


class Decode85(unittest.TestCase):
    def test_both_pairs_have_unresolved_cause_and_exact_deltas(self):
        first, second = analyze_pairs(document())
        self.assertEqual(first["decode_delta_ns"], Decimal("29698239"))
        self.assertEqual(second["decode_delta_ns"], Decimal("170000795"))
        self.assertEqual(first["e2e_delta_ns"], Decimal("-48228502.27"))
        self.assertEqual(second["e2e_delta_ns"], Decimal("181228399.27"))
        self.assertEqual(first["queue_delta_ns"], Decimal("-14852.0048243"))
        self.assertEqual(second["queue_delta_ns"], Decimal("-635.0164764"))
        self.assertIsNone(first["resume_after_decode"])
        self.assertIsNone(second["resume_after_decode"])
        self.assertEqual([first["cause"], second["cause"]], ["unresolved", "unresolved"])
        self.assertIn("decode-phase", first["missing_observation"])

    def test_prefill_direction_is_not_shared(self):
        first, second = analyze_pairs(document())
        self.assertEqual(first["prefill_delta_ns"], Decimal("-62097051.997"))
        self.assertEqual(second["prefill_delta_ns"], Decimal("30909140.999"))

    def test_mismatch_preemption_and_missing_metrics_are_rejected(self):
        for changes in ({"cache": 0}, {"content": "0" * 64}, {"profile": "0" * 64}):
            with self.subTest(changes=changes):
                data = document()
                data["B08"].update(changes)
                with self.assertRaises(ValueError):
                    analyze_pairs(data)
        data = document()
        data["B12"]["engine_delta"]["num_preemptions_total"] = "1.0"
        with self.assertRaises(ValueError):
            analyze_pairs(data)
        data = document()
        del data["B08"]["engine_delta"]["request_decode_time_seconds_sum"]
        with self.assertRaises(ValueError):
            analyze_pairs(data)
        data = document()
        data["A10"]["engine_delta"]["inter_token_latency_seconds_sum"] = "0.34489704400"
        with self.assertRaises(ValueError):
            analyze_pairs(data)

    def test_missing_worker_and_bad_counts_do_not_create_evidence(self):
        data = document()
        del data["B12"]["worker"]
        with self.assertRaises(ValueError):
            analyze_pairs(data)
        data = document()
        data["B12"]["worker"] = {}
        with self.assertRaises(ValueError):
            analyze_pairs(data)
        data = document()
        data["A10"]["engine_delta"]["request_decode_time_seconds_count"] = "2.0"
        with self.assertRaises(ValueError):
            analyze_pairs(data)

    def test_resume_delay_cannot_be_selected_as_decode_cause(self):
        data = document()
        handoff = data["B12"]["worker"]["handoff_ns"]
        handoff["settled_to_grant"] *= 100
        handoff["settled_to_first"] = (handoff["settled_to_grant"]
                                       + handoff["grant_to_first"])
        first, second = analyze_pairs(data)
        self.assertEqual(second["decode_delta_ns"], Decimal("170000795"))
        self.assertEqual(second["cause"], "unresolved")
        self.assertIsNone(second["resume_after_decode"])

    def test_resume_order_requires_absolute_same_clock_evidence(self):
        data = document()
        worker = data["B12"]["worker"]
        worker.update(delivery_ns=100, resume_grant_ns=101)
        self.assertIs(analyze_pairs(data)[1]["resume_after_decode"], True)
        worker["resume_grant_ns"] = 99
        with self.assertRaises(ValueError):
            analyze_pairs(data)


if __name__ == "__main__":
    unittest.main()
