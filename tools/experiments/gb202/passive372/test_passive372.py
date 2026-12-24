# SPDX-License-Identifier: MIT
"""Offline tests for bounded no-plugin counter/group linkage."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from passive372 import link_ordinal

CLOCK = "host:monotonic"
GENERATION = "generation-1"


def scrape(start, end, count):
    return dict(start_ns=start, end_ns=end, cumulative_count=count,
                generation=GENERATION, clock_id=CLOCK)


def client_groups():
    lengths = [4] + [6] * 10
    result = []
    now = 12
    for tokens in lengths:
        result.append(dict(tokens=tokens, client_time_ns=now, clock_id=CLOCK))
        now += 5
    return result


def scrapes():
    return [scrape(0, 10, 0), scrape(10, 20, 2), scrape(20, 30, 5),
            scrape(30, 40, 8), scrape(40, 50, 11)]


class Passive372Tests(unittest.TestCase):
    def link(self, **overrides):
        kwargs = dict(scrapes=scrapes(), groups=client_groups(),
                      active_request_ids=("request-1",), generation=GENERATION,
                      clock_id=CLOCK, client_clock_id=CLOCK,
                      phase="decode", complete=True)
        kwargs.update(overrides)
        return link_ordinal(**kwargs)

    def test_complete_single_request_links_by_ordinal_with_bounded_lag(self):
        result = self.link()
        self.assertEqual(result["status"], "linked")
        self.assertEqual(len(result["events"]), 11)
        self.assertEqual(result["events"][0]["ordinal"], 0)
        self.assertEqual(result["events"][0]["engine_interval_ns"], (10, 20))
        self.assertEqual(result["events"][0]["lag_lower_ns"], 0)
        self.assertEqual(result["events"][0]["lag_upper_ns"], 2)
        self.assertEqual(result["events"][0]["group_tokens"], 4)
        self.assertIsNone(result["events"][0]["engine_timestamp_exact_ns"])
        self.assertIsNone(result["per_token_itl"])

    def test_two_requests_in_different_phases_cannot_be_attributed(self):
        result = self.link(active_request_ids=("request-1", "request-2"))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "multi-request-unattributed")
        self.assertIn("request_id", result["required_internal_signal"])

    def test_counter_total_or_order_mismatch_is_unknown(self):
        changed = scrapes()
        changed[-1]["cumulative_count"] = 10
        result = self.link(scrapes=changed)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "count-mismatch")
        changed = scrapes()
        changed[2]["cumulative_count"] = 1
        result = self.link(scrapes=changed)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "counter-order")

    def test_scrape_coverage_gap_is_unknown(self):
        changed = scrapes()
        changed[1]["start_ns"] = 11
        result = self.link(scrapes=changed)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "coverage-gap")

    def test_mixed_phase_or_incomplete_sequence_is_unknown(self):
        result = self.link(phase="mixed")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "phase-boundary")
        result = self.link(complete=False)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "incomplete-coverage")

    def test_clock_mismatch_is_unknown(self):
        result = self.link(client_clock_id="other-clock")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "clock-mismatch")

    def test_generation_mismatch_is_unknown(self):
        changed = scrapes()
        changed[1]["generation"] = "other-generation"
        result = self.link(scrapes=changed)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "generation-mismatch")

    def test_missing_client_event_is_unknown(self):
        groups = client_groups()[:-1]
        result = self.link(groups=groups)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "count-mismatch")

    def test_impossible_lag_bound_is_rejected(self):
        groups = client_groups()
        groups[0]["client_time_ns"] = 1
        result = self.link(groups=groups)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "inconsistent-time")

    def test_report_separates_working_single_link_and_required_signal(self):
        report = json.loads((REPO / "reports" / "passive372-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "passive372.v1")
        self.assertEqual(report["task_id"], "NEURO-PASSIVE372-20261224")
        self.assertTrue(report["single_request_ordinal_link_works"])
        self.assertTrue(report["multi_request_attribution_unavailable"])
        self.assertTrue(report["exact_engine_time_not_fabricated"])
        self.assertIn("iteration_index", report["required_internal_signal"])
        self.assertIn("post_truncation_group_tokens", report["required_internal_signal"])
        self.assertFalse(report["hardware_used"])


if __name__ == "__main__":
    unittest.main()
