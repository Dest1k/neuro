# SPDX-License-Identifier: MIT
"""Continuous-usage prefix confirmation and first-visible boundary tests."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from visible378 import confirm_prefix, first_useful

CLOCK = "host:monotonic"


def steps(tokens, *, clock_id=CLOCK):
    return [dict(step_index=index, tokens_after_truncation=value,
                 clock_id=clock_id, generation=1)
            for index, value in enumerate(tokens)]


def usages(values, *, clock_id=CLOCK, generation=1):
    return [dict(completion_tokens=value, clock_id=clock_id, generation=generation)
            for value in values]


class Visible378Tests(unittest.TestCase):
    def confirm(self, steps_value, usages_value, *, final_usage=None, done=False,
                clock_id=CLOCK, generation=1):
        return confirm_prefix(steps_value, usages_value, final_usage=final_usage,
                              done=done, clock_id=clock_id, generation=generation)

    def test_continuous_usage_confirms_whole_prefix_not_group_shape(self):
        result = self.confirm(steps([2, 3]), usages([0, 2, 5, 5]),
                              final_usage=5, done=True)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(result["confirmed_tokens"], 5)
        self.assertEqual(result["confirmed_steps"], 2)
        self.assertEqual(result["first_ordinal"], 0)
        self.assertEqual(result["last_ordinal"], 1)
        self.assertEqual(result["partial_next_tokens"], 0)
        self.assertIsNone(result["exact_intervals_ns"])
        self.assertIsNone(result["per_token_itl"])

    def test_usage_inside_next_group_is_only_partial_prefix(self):
        result = self.confirm(steps([2, 3]), usages([2, 4]))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["confirmed_steps"], 1)
        self.assertEqual(result["confirmed_tokens"], 2)
        self.assertEqual(result["last_ordinal"], 0)
        self.assertEqual(result["partial_next_tokens"], 2)
        self.assertNotEqual(result["status"], "confirmed")

    def test_done_with_usage_mismatch_is_unknown_not_success(self):
        result = self.confirm(steps([2, 3]), usages([2, 5]), final_usage=4, done=True)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "final-usage-mismatch")
        self.assertEqual(result["confirmed_tokens"], 0)

    def test_nonmonotonic_usage_and_counter_reset_are_unknown(self):
        result = self.confirm(steps([2, 3]), usages([2, 1]))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "counter-order")
        result = self.confirm(steps([2, 3]), usages([2, 5], generation=2))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "generation-mismatch")

    def test_missing_step_ledger_or_gap_prevents_exact_range(self):
        result = self.confirm(None, usages([2, 5]))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "missing-step-ledger")
        gapped = steps([2, 2])
        gapped[1]["step_index"] = 2
        result = confirm_prefix(gapped, usages([2, 4]), clock_id=CLOCK, generation=1)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "incomplete-coverage")

    def test_zero_token_steps_remain_explicit_in_range(self):
        result = self.confirm(steps([0, 2]), usages([0, 2]), final_usage=2, done=True)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(result["confirmed_steps"], 2)
        self.assertEqual(result["confirmed_tokens"], 2)
        self.assertEqual(result["last_ordinal"], 1)

    def test_done_without_final_usage_is_unknown(self):
        result = self.confirm(steps([2, 3]), usages([2, 5]), done=True)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "final-usage-missing")

    def test_clock_mismatch_is_unknown(self):
        result = self.confirm(steps([2, 3], clock_id="other-clock"), usages([2, 5]))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "clock-mismatch")

    def test_first_useful_is_not_first_token_time(self):
        events = [dict(visible_ns=10, content=" ", reasoning=None),
                  dict(visible_ns=11, content="\u200b", reasoning=None)]
        self.assertEqual(first_useful(events), 11)
        self.assertIsNone(first_useful([dict(visible_ns=10, content=" ", reasoning=None)]))
        self.assertIsNone(first_useful([dict(visible_ns=10, content=None, stop_reason="stop")])
        )

    def test_reasoning_and_content_use_the_same_visibility_boundary(self):
        events = [dict(visible_ns=10, content=" ", reasoning=None),
                  dict(visible_ns=11, content=None, reasoning="A"),
                  dict(visible_ns=12, content="B", reasoning=None)]
        self.assertEqual(first_useful(events), 11)

    def test_reasoning_content_is_a_visibility_field_not_a_timestamp(self):
        events = [dict(visible_ns=10, content=" ", reasoning_content=None),
                  dict(visible_ns=11, content=None, reasoning_content="A")]
        self.assertEqual(first_useful(events), 11)

    def test_mixed_reasoning_priority_matches_stepvisible(self):
        self.assertEqual(first_useful([
            dict(visible_ns=10, content="B", reasoning=" ", reasoning_content="A")
        ]), 10)
        self.assertIsNone(first_useful([
            dict(visible_ns=11, content=None, reasoning=" ", reasoning_content="A")
        ]))
        self.assertIsNone(first_useful([
            dict(visible_ns=12, content=" ", reasoning="A", reasoning_content=None)
        ]))

    def test_report_binds_usage_prefix_and_final_mismatch_boundaries(self):
        report = json.loads((REPO / "reports" / "visible378-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "visible378.v1")
        self.assertEqual(report["task_id"], "NEURO-VISIBLE378-20261224")
        self.assertTrue(report["usage_prefix_confirmation"])
        self.assertTrue(report["exact_group_shape_not_proven_by_usage"])
        self.assertTrue(report["final_usage_mismatch_rejected"])
        self.assertTrue(report["pre_sse_boundary_explicit"])
        self.assertTrue(report["text_or_original_ids_not_recorded"])
        self.assertFalse(report["hardware_used"])


if __name__ == "__main__":
    unittest.main()
