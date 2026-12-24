# SPDX-License-Identifier: MIT
import hashlib
from pathlib import Path
import subprocess
import unittest

from clockmap384 import assess_boottime


_REPOSITORY = Path(__file__).resolve().parents[4]


def _git_source(commit, relative):
    return subprocess.run(
        ["git", "show", f"{commit}:{relative}"],
        cwd=_REPOSITORY,
        check=True,
        capture_output=True,
    ).stdout


class ClockMap384Test(unittest.TestCase):
    def setUp(self):
        self.evidence = dict(
            source_ns=120,
            iteration_ns=110,
            arrival_ns=125,
            content_ns=100,
            stop_ns=200,
            now_ns=130,
            ttl_ns=100,
        )

    def assess(self, **changes):
        return assess_boottime(**dict(self.evidence, **changes))

    def test_common_boottime_covers_iteration_and_stop(self):
        result = self.assess()
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["outcome"], "covered")
        self.assertEqual(result["delivery_ns"], 5)
        self.assertEqual(result["frontend_lag_ns"], 10)
        self.assertEqual(result["expires_ns"], 210)
        self.assertEqual(result["stop_margin_ns"], 10)

    def test_arrival_after_content_does_not_refresh_an_old_iteration(self):
        result = self.assess(iteration_ns=90)
        self.assertEqual(result["outcome"], "stale-iteration")

    def test_two_streams_use_the_latest_content_boundary(self):
        latest_content_ns = 105
        first = self.assess(content_ns=latest_content_ns)
        second = self.assess(content_ns=latest_content_ns, iteration_ns=104,
                             source_ns=160, arrival_ns=165, now_ns=170)
        self.assertEqual(first["outcome"], "covered")
        self.assertEqual(second["outcome"], "stale-iteration")

    def test_fresh_wall_pair_cannot_override_an_old_boottime_iteration(self):
        wall_now_ns = 10_000
        iteration_wall_ns = 9_995
        self.assertLess(wall_now_ns - iteration_wall_ns, 100)
        self.assertEqual(self.assess(iteration_ns=90)["outcome"],
                         "stale-iteration")

    def test_content_boundary_is_strict(self):
        self.assertEqual(self.assess(iteration_ns=100)["outcome"],
                         "stale-iteration")

    def test_queue_delay_consumes_the_original_expiry_budget(self):
        result = self.assess(source_ns=200, iteration_ns=190, arrival_ns=280,
                             now_ns=280, stop_ns=295)
        self.assertEqual(result["outcome"], "stop-uncovered")

    def test_load_change_is_measured_without_extending_freshness(self):
        result = self.assess(arrival_ns=180, now_ns=180)
        self.assertEqual(result["outcome"], "covered")
        self.assertEqual(result["delivery_ns"], 60)
        self.assertEqual(result["expires_ns"], 210)

    def test_expiry_and_stop_boundaries_are_closed(self):
        self.assertEqual(self.assess(now_ns=210, stop_ns=220)["outcome"], "expired")
        self.assertEqual(self.assess(stop_ns=130)["outcome"], "stop-expired")
        self.assertEqual(self.assess(stop_ns=210)["outcome"], "stop-uncovered")

    def test_missing_iteration_or_any_other_required_input_is_no_data(self):
        for name in self.evidence:
            with self.subTest(name=name):
                self.assertEqual(self.assess(**{name: None})["outcome"], "no_data")

    def test_future_or_inverted_timestamps_are_integrity_failures(self):
        for changes in (
            {"iteration_ns": 121},
            {"arrival_ns": 119},
            {"now_ns": 119},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.assess(**changes)["outcome"], "integrity")

    def test_scale_discontinuity_during_a_series_is_rejected(self):
        self.assertEqual(self.assess(previous_source_ns=121)["outcome"],
                         "discontinuity")
        self.assertEqual(self.assess(previous_iteration_ns=111)["outcome"],
                         "discontinuity")

    def test_every_covered_result_satisfies_all_bounds(self):
        outcomes = []
        for content in (90, 100):
            for iteration in (90, 100, 110):
                for source in (100, 110, 120):
                    for arrival in (120, 130, 200):
                        for now in (130, 200, 210):
                            for stop in (140, 200, 210, 220):
                                result = self.assess(
                                    content_ns=content, iteration_ns=iteration,
                                    source_ns=source, arrival_ns=arrival,
                                    now_ns=now, stop_ns=stop,
                                )
                                outcomes.append(result["outcome"])
                                if result["outcome"] == "covered":
                                    self.assertGreater(iteration, content)
                                    self.assertLessEqual(iteration, source)
                                    self.assertLessEqual(source, arrival)
                                    self.assertLessEqual(arrival, now)
                                    self.assertLess(now, stop)
                                    self.assertLess(stop, min(iteration, source) + 100)
        self.assertIn("covered", outcomes)
        self.assertIn("stop-uncovered", outcomes)
        self.assertIn("stale-iteration", outcomes)

    def test_reviewed_source_hashes_pin_the_clock_domains(self):
        sources = (
            (
                "d2f7639773139075587fd3abd2b791c09eee68e5",
                "tools/experiments/gb202/bridge244/bridge244.py",
                "e4cc37be5f7661ee300757bc6919e1947f694611f141aa4b5d3f3886920aed05",
            ),
            (
                "91f57ec32bd272cd2c868d967b9540cc81782419",
                "tools/experiments/gb202/decode359/reader359.py",
                "3c381753c7728db5b5f5b02aad08112fba4801e45ee75c2438e802da4f6d718c",
            ),
            (
                "91f57ec32bd272cd2c868d967b9540cc81782419",
                "tools/experiments/gb202/decode359/tap359.py",
                "3d46667f396e834cb28b78b2c77ec11ddb56710fe61666e5040538423cd6daf3",
            ),
        )
        for commit, relative, expected in sources:
            with self.subTest(relative=relative):
                self.assertEqual(hashlib.sha256(_git_source(commit, relative)).hexdigest(),
                                 expected)


if __name__ == "__main__":
    unittest.main()
