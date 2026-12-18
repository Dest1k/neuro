"""Offline observations for a single stock process with four contexts."""
from itertools import combinations_with_replacement, pairwise, product
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/experiments/gb202"))
from stock_observation import collected_coverage, coverage


def series():
    return [dict(interval_ns=[t, t+3], run_token="one-run", source="miner_console",
                 resident_count=4, resident_gpus=[0, 1, 2, 3], enabled_count=4,
                 known_enabled=dict.fromkeys(range(4), True))
            for t in (10, 20, 30, 40)]


class CoverageTests(unittest.TestCase):
    def test_limit_includes_read_duration(self):
        self.assertEqual(coverage(series(), 0, 50, 13),
                         {"samples": 4, "max_separation_bound_ns": 13})
        with self.assertRaisesRegex(ValueError, "coverage gap"):
            coverage(series(), 0, 50, 12)

    def test_no_extension_to_window_edges(self):
        rows = series()
        for subset in (rows[1:], rows[:-1], rows[:1]+rows[2:], [], rows[:1]):
            with self.assertRaises(ValueError):
                coverage(subset, 0, 50, 13)

    def test_missing_partial_paused_or_other_process(self):
        for changes in (dict(resident_gpus=[0, 0, 1, 2]), dict(resident_gpus=[0, True, 2, 3]),
                        dict(resident_gpus=[0, 1, 3]), dict(resident_count=3),
                        dict(enabled_count=None), dict(enabled_count=0),
                        dict(source="coordinator_frozen"), dict(run_token="other"),
                        dict(interval_ns=[22, 30]), dict(interval_ns=[30, 29])):
            rows = series()
            rows[2].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                coverage(rows, 0, 50, 13)

    def test_no_sorting_or_implicit_fill(self):
        rows = series()
        for bad in (None, {}, rows[0], rows[3]):
            with self.assertRaises(ValueError):
                coverage(rows[:2]+[bad]+rows[3:], 0, 50, 100)

    def test_dominant_window_edges(self):
        for intervals, end, bound in (([[20, 25], [26, 29]], 30, 25),
                                      ([[0, 2], [4, 9]], 25, 21)):
            samples = [dict(row, interval_ns=t) for row, t in zip(series(), intervals)]
            self.assertEqual(coverage(samples, 0, end, bound)["max_separation_bound_ns"], bound)
            with self.assertRaisesRegex(ValueError, "coverage gap"):
                coverage(samples, 0, end, bound - 1)

    def test_bound_matches_every_placement_on_a_small_clock(self):
        # Independent oracle: vary the instant of every read within its interval.
        for size in (2, 3, 4):
            for times in combinations_with_replacement(range(9), 2 * size):
                starts = times[::2]
                if len(set(starts)) != size:
                    continue
                spans = list(zip(starts, times[1::2]))
                rows = [dict(row, interval_ns=list(span)) for row, span in zip(series(), spans)]
                placements = product(*(range(a, b + 1) for a, b in spans))
                worst = max(b - a for points in placements for a, b in pairwise((0, *points, 9)))
                self.assertEqual(coverage(rows, 0, 9, worst)["max_separation_bound_ns"], worst)
                with self.assertRaisesRegex(ValueError, "coverage gap"):
                    coverage(rows, 0, 9, worst - 1)

    def test_enabled_mask_before_and_after_json(self):
        for rows, key in ((series(), 2), (json.loads(json.dumps(series())), "2")):
            self.assertEqual(coverage(rows, 0, 50, 13)["samples"], 4)
            for value in (False, None, 1, "true"):
                rows[1]["known_enabled"][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    coverage(rows, 0, 50, 13)
            del rows[1]["known_enabled"][key]
            with self.assertRaises(ValueError):
                coverage(rows, 0, 50, 13)

    def test_no_enablement_inferred_from_totals(self):
        rows = series()
        del rows[0]["known_enabled"]
        with self.assertRaises(ValueError):
            coverage(rows, 0, 50, 13)
        for mask in (None, [True]*4, dict.fromkeys(range(5), True),
                     dict.fromkeys((False, 1, 2, 3), True),
                     dict.fromkeys((0, "1", 2, 3), True)):
            rows[0]["known_enabled"] = mask
            with self.subTest(mask=mask), self.assertRaises(ValueError):
                coverage(rows, 0, 50, 13)

    def test_raw_scope_must_stay_on_same_running_generation(self):
        status = dict(boot="boot-a", srb_state="running", miner_running=True,
                      miner_paused=False, miner_generation=2, runtime_generation=5,
                      gpu_unknown=False, stop_failed=False)
        rows = [dict(row, scope=status) for row in series()]
        self.assertEqual(coverage(rows, 0, 50, 13)["samples"], 4)
        for change in (dict(boot="boot-b"), dict(miner_generation=3),
                       dict(runtime_generation=6), dict(srb_state="paused"),
                       dict(miner_paused=True), dict(gpu_unknown=True),
                       dict(stop_failed=True), dict(miner_running=1),
                       dict(runtime_generation=True), dict(miner_generation=-1),
                       dict(boot="")):
            rows[1]["scope"] = dict(status, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                coverage(rows, 0, 50, 13)
        for bad in (None, {}, dict(status, miner_generation=True)):
            with self.subTest(scope=bad), self.assertRaises(ValueError):
                coverage([dict(row, scope=bad) for row in rows], 0, 50, 13)
        del rows[1]["scope"]
        with self.assertRaises(ValueError):
            coverage(rows, 0, 50, 13)

    def test_explicit_bounds_required(self):
        for args in ((50, 0, 13), (False, 50, 13), (0, 50, 0), (0, 42, 13)):
            with self.assertRaises(ValueError):
                coverage(series(), *args)


def records():
    state = dict(srb_state="running", miner_running=True, miner_paused=False,
                 miner_generation=2, runtime_generation=5, gpu_unknown=False, stop_failed=False)
    return [dict(schema=1, clock=["UTC", "boot-a"], miner=state.copy(), missing=["cpu"],
                 miner_gpu=dict(sample, run_token="a" * 64))
            for sample in json.loads(json.dumps(series()))]


class CollectorTests(unittest.TestCase):
    def test_batch_is_anchored_to_the_observer_boot(self):
        rows = records()
        original = json.dumps(rows)
        self.assertEqual(collected_coverage(iter(rows), 0, 50, 13, boot_id="boot-a"),
                         {"samples": 4, "max_separation_bound_ns": 13})
        self.assertEqual(json.dumps(rows), original)
        for boot in ("boot-b", None, "", 1):
            with self.subTest(boot=boot), self.assertRaises(ValueError):
                collected_coverage(rows, 0, 50, 13, boot_id=boot)

    def test_repeated_token_cannot_join_different_generations(self):
        for changed in (dict(runtime_generation=6), dict(miner_generation=3),
                        dict(miner_generation=True), dict(miner_paused=True),
                        dict(gpu_unknown=True), dict(miner_pause_mode="freeze")):
            rows = records()
            rows[2]["miner"].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                collected_coverage(rows, 0, 50, 13, boot_id="boot-a")

    def test_incomplete_or_failed_record_never_falls_back_to_inner_sample(self):
        for changed in (dict(schema=True), dict(clock=["UTC", "boot-b"]), dict(clock=[]),
                        dict(miner=None), dict(miner_gpu=None), dict(missing=["miner"]),
                        dict(miner_parse_error=True), dict(miner_gpu_parse_error=True),
                        dict(poll_error="timeout"), dict(ssh_exit=1)):
            rows = records()
            rows[1].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                collected_coverage(rows, 0, 50, 13, boot_id="boot-a")

    def test_reject_raw_fields_or_broken_identity_in_collected_samples(self):
        for changed in (dict(scope=None), dict(witness={}), dict(enabled_count=3),
                        dict(run_token="b" * 64), dict(run_token="invalid")):
            rows = records()
            rows[1]["miner_gpu"].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                collected_coverage(rows, 0, 50, 13, boot_id="boot-a")
        rows = records()
        for row in rows:
            row["miner_gpu"]["run_token"] = "invalid"
        with self.assertRaises(ValueError):
            collected_coverage(rows, 0, 50, 13, boot_id="boot-a")


if __name__ == "__main__":
    unittest.main()
