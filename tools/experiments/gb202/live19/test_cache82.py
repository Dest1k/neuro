"""Offline CACHE82 tests, including the published A06/B07 JSON."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cache82 import assess_long_cache, compare_series


def make_series(size):
    plan = []
    for index in range(size):
        plan.append(dict(rid=f"{index + 1:032x}", body_sha256=f"{index + 1:064x}",
                         response_sha256=f"{index + 2:064x}", prompt_tokens=100 + index,
                         completion_tokens=10 + index, mode="parallel", position=index,
                         planned_offset_ns=index * 10, check_order="parallel",
                         model_config_sha256="c" * 64, cache_policy="preserve"))
    control, trial = [], []
    for index, entry in enumerate(plan):
        row = dict(entry, cache_tokens=0, cache_source="usage", mode="parallel",
                   position=index, planned_offset_ns=index * 10,
                   initial_running=0, initial_waiting=0, check_order="parallel",
                   model_config_sha256="c" * 64, cache_policy="preserve",
                   ok=True, error_free=True, digest_match=True,
                   assignment_match=True, answer_correct=True, http_status=200,
                   start_ns=1000 + index * 100, finish_ns=1050 + index * 100,
                   completion_rank=index + 1)
        control.append(row)
        trial.append(dict(row, kraken=True, finish_ns=row["finish_ns"] + 10,
                          completion_rank=size - index))
    for row in control:
        row["kraken"] = False
    return plan, control, trial


def published_document():
    path = Path(__file__).resolve().parents[4] / "docs/gb202-live19-scale26-long-cache-20261223.json"
    return json.loads(path.read_text())


class Cache82(unittest.TestCase):
    def test_published_a06_b07_cache_mismatch_is_excluded(self):
        document = published_document()
        result = assess_long_cache(document)
        self.assertEqual(result, dict(eligible=False, reason="cache mismatch",
                                      cache_tokens=[0, 256]))
        self.assertEqual(document["A06"]["input_output"],
                         document["B07"]["input_output"])

    def test_all_sizes_use_plan_order_and_keep_completion_reordering(self):
        for size in range(1, 9):
            with self.subTest(size=size):
                plan, control, trial = make_series(size)
                result = compare_series(list(reversed(control)), trial, plan)
                self.assertEqual([row["rid"] for row in result],
                                 [entry["rid"] for entry in plan])
                self.assertTrue(all(row["elapsed_delta_ns"] == 10 for row in result))
                self.assertEqual(result[0]["completion_rank_delta"], size - 1)

    def test_condition_response_and_cache_mismatches_are_rejected(self):
        cases = (("cache_tokens", 1), ("initial_waiting", 1),
                 ("check_order", "serial"), ("mode", "sequential"),
                 ("planned_offset_ns", 999), ("cache_source", None),
                 ("answer_correct", False), ("assignment_match", False),
                 ("http_status", 503))
        for field, value in cases:
            with self.subTest(field=field):
                plan, control, trial = make_series(2)
                trial[0][field] = value
                with self.assertRaises(ValueError):
                    compare_series(control, trial, plan)
        plan, control, trial = make_series(1)
        trial[0]["cache_tokens"] = trial[0]["prompt_tokens"] + 1
        with self.assertRaises(ValueError):
            compare_series(control, trial, plan)

    def test_missing_duplicate_and_extra_requests_are_not_selectable(self):
        for mode in ("missing", "duplicate", "extra"):
            with self.subTest(mode=mode):
                plan, control, trial = make_series(2)
                if mode == "missing":
                    control.pop()
                elif mode == "duplicate":
                    control.append(deepcopy(control[0]))
                else:
                    extra = deepcopy(control[0])
                    extra["rid"] = "f" * 32
                    control.append(extra)
                with self.assertRaises(ValueError):
                    compare_series(control, trial, plan)

    def test_preplanned_conditions_cannot_change_in_both_arms(self):
        for field, value in (("mode", "sequential"), ("planned_offset_ns", 999),
                             ("check_order", "serial"), ("model_config_sha256", "d" * 64),
                             ("position", 7)):
            with self.subTest(field=field):
                plan, control, trial = make_series(2)
                control[0][field] = trial[0][field] = value
                with self.assertRaises(ValueError):
                    compare_series(control, trial, plan)

    def test_long_cache_rejects_missing_values_and_preserves_noncache_reason(self):
        for value in (None, -1, True, 372):
            with self.subTest(value=value):
                document = published_document()
                for leg in ("A06", "B07"):
                    for field in ("cache_tokens", "cached_from_usage", "cache_delta"):
                        document[leg][field] = value
                with self.assertRaises(ValueError):
                    assess_long_cache(document)
        document = published_document()
        for leg in ("A06", "B07"):
            document[leg].update(cache_tokens=0, cached_from_usage=0, cache_delta=0)
        document["matched"].update(cache=True, authority=False)
        result = assess_long_cache(document)
        self.assertEqual(result["reason"], "ineligible evidence")
        self.assertEqual(result["cache_tokens"], [0, 0])
        self.assertFalse(result["eligible"])

    def test_malformed_geometry_and_completion_history_are_rejected(self):
        cases = (("position", True), ("initial_running", -1),
                 ("planned_offset_ns", -1), ("mode", "unknown"),
                 ("check_order", "unknown"), ("cache_policy", "clear"),
                 ("model_config_sha256", "bad"))
        for field, value in cases:
            with self.subTest(field=field):
                plan, control, trial = make_series(2)
                control[0][field] = trial[0][field] = value
                with self.assertRaises(ValueError):
                    compare_series(control, trial, plan)
        plan, control, trial = make_series(2)
        control[1]["completion_rank"] = control[0]["completion_rank"]
        with self.assertRaises(ValueError):
            compare_series(control, trial, plan)

    def test_no_best_latency_substitution_for_a_cache_mismatch(self):
        plan, control, trial = make_series(2)
        trial[0]["cache_tokens"] = 1
        trial[0]["finish_ns"] = trial[0]["start_ns"] + 1
        with self.assertRaisesRegex(ValueError, "cache mismatch"):
            compare_series(control, trial, plan)


if __name__ == "__main__":
    unittest.main()
