# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE),
    str(HERE.parent / "live19"),
    str(HERE.parent / "usage237"),
    str(HERE.parent / "isolate64"),
]

import progress
import serial417
import test_serial417

if __package__:
    from .grouplag452 import compare
else:
    from grouplag452 import compare


class TestGroupLag452(unittest.TestCase):
    def fixture(self):
        case = test_serial417.Serial()
        case.setUp()
        return case

    def records(self, case):
        rows = {role: case.record(role) for role in ("OBS", "Q")}
        activations = {
            role: ("container-" + role, "activation-" + role)
            for role in ("OBS", "Q")
        }
        return rows, activations

    def invoke(self, case, rows=None, *, verified=True, same_recipe=True,
               tolerance_ns=1):
        if rows is None:
            rows, _ = self.records(case)
        _, activations = self.records(case)
        return compare(
            rows,
            seal="seal",
            activations=activations,
            plans=case.plans,
            verified=verified,
            same_recipe=same_recipe,
            tolerance_ns=tolerance_ns,
        )

    def capture(self, case, rows):
        _, activations = self.records(case)
        return serial417.captures(
            rows,
            seal="seal",
            activations=activations,
            plans=case.plans,
            verified=True,
            same_recipe=True,
        )

    def test_real_serial_pair_from_both_anchors(self):
        case = self.fixture()
        rows, _ = self.records(case)
        result = self.invoke(case, rows, tolerance_ns=1)

        q_start = [(23, 64), (34, 136), (41, 192)]
        obs_start = [(27, 64), (34, 136), (41, 192)]
        q_group = [(0, 64), (11, 136), (18, 192)]
        obs_group = [(0, 64), (7, 136), (14, 192)]
        self.assertEqual(result, {
            "relative_to_start": {
                "compare": progress.compare(q_start, obs_start),
                "run_lag": progress.run_lag(q_start, obs_start, 1),
            },
            "relative_to_first_group": {
                "compare": progress.compare(q_group, obs_group),
                "run_lag": progress.run_lag(q_group, obs_group, 1),
            },
        })
        self.assertEqual(result["relative_to_start"]["compare"], {
            "total": 192,
            "max_lag_ns": 4,
            "max_lead_ns": 0,
            "late_count": 64,
            "lag_area_ns": 256,
        })
        self.assertEqual(
            result["relative_to_start"]["run_lag"], (1, 64, 192))
        self.assertEqual(
            result["relative_to_first_group"]["compare"]["max_lead_ns"], 4)
        self.assertEqual(
            result["relative_to_first_group"]["run_lag"], (0, 0, 0))
        self.assertEqual(
            self.capture(case, rows)["observer_minus_q"]["full_ns"], 0)

    def test_same_full_end_different_middle(self):
        case = self.fixture()
        case.r["chunk_ns"] = [28, 33, 42]
        case.r["usage_samples"] = [
            [18, 0], [28, 64], [33, 136], [42, 192]]
        rows, _ = self.records(case)
        self.assertEqual(
            self.capture(case, rows)["observer_minus_q"]["full_ns"], 0)
        result = self.invoke(case, rows, tolerance_ns=0)

        self.assertEqual(result["relative_to_start"], {
            "compare": {
                "total": 192,
                "max_lag_ns": 4,
                "max_lead_ns": 2,
                "late_count": 64,
                "lag_area_ns": 256,
            },
            "run_lag": (1, 64, 256),
        })
        self.assertEqual(result["relative_to_first_group"], {
            "compare": {
                "total": 192,
                "max_lag_ns": 0,
                "max_lead_ns": 6,
                "late_count": 0,
                "lag_area_ns": 0,
            },
            "run_lag": (0, 0, 0),
        })

    def test_only_the_middle_group_is_late(self):
        case = self.fixture()
        case.r.update(content_first_ns=24, chunk_ns=[24, 39, 42],
                      usage_samples=[[18, 0], [24, 64], [39, 136], [42, 192]])
        rows, _ = self.records(case)
        delta = self.capture(case, rows)["observer_minus_q"]
        self.assertEqual((delta["ttfc_ns"], delta["full_ns"]), (0, 0))
        for series in self.invoke(case, rows, tolerance_ns=1).values():
            self.assertEqual(series["compare"], dict(
                total=192, max_lag_ns=4, max_lead_ns=0,
                late_count=72, lag_area_ns=288))
            self.assertEqual(series["run_lag"], (65, 136, 216))
        for series in self.invoke(case, rows, tolerance_ns=4).values():
            self.assertEqual(series["run_lag"], (0, 0, 0))

    def test_different_group_sizes_and_counts(self):
        case = self.fixture()
        case.r.update(content_first_ns=24, chunk_ns=[24, 42],
                      usage_samples=[[18, 0], [24, 80], [42, 192]])
        for series in self.invoke(case, tolerance_ns=0).values():
            self.assertEqual(series["compare"], dict(
                total=192, max_lag_ns=7, max_lead_ns=11,
                late_count=56, lag_area_ns=392))
            self.assertEqual(series["run_lag"], (81, 136, 392))

    def test_first_text_shift(self):
        case = self.fixture()
        case.r["content_first_ns"] = 32
        case.r["chunk_ns"] = [32, 35, 42]
        case.r["usage_samples"] = [
            [18, 0], [32, 64], [35, 136], [42, 192]]
        rows, _ = self.records(case)
        self.assertEqual(
            self.capture(case, rows)["observer_minus_q"]["full_ns"], 0)
        result = self.invoke(case, rows, tolerance_ns=0)

        self.assertEqual(result["relative_to_start"], {
            "compare": {
                "total": 192,
                "max_lag_ns": 8,
                "max_lead_ns": 0,
                "late_count": 64,
                "lag_area_ns": 512,
            },
            "run_lag": (1, 64, 512),
        })
        self.assertEqual(result["relative_to_first_group"], {
            "compare": {
                "total": 192,
                "max_lag_ns": 0,
                "max_lead_ns": 8,
                "late_count": 0,
                "lag_area_ns": 0,
            },
            "run_lag": (0, 0, 0),
        })

    def test_incomparability_returns_none(self):
        case = self.fixture()
        self.assertIsNone(self.invoke(
            case, same_recipe=False, tolerance_ns=0))

        case = self.fixture()
        case.events["Q"]["report"]["cached_tokens"] = 256
        self.assertIsNone(self.invoke(case, tolerance_ns=0))

    def test_missing_groups_return_none(self):
        for role, fault in (
                ("OBS", dict(usage_samples=[])),
                ("Q", dict(reasoning_tokens=None)),
                ("OBS", dict(chunk_ns=[28, 42]))):
            with self.subTest(role=role, fault=fault):
                case = self.fixture()
                case.events[role]["report"].update(fault)
                rows, _ = self.records(case)
                self.assertIsNotNone(
                    self.capture(case, rows)["observer_minus_q"])
                self.assertIsNone(self.invoke(case, rows, tolerance_ns=0))

    def test_bad_pair_is_refused(self):
        case = self.fixture()
        rows, activations = self.records(case)
        bad_rows = {
            "partial": dict(rows, OBS=dict(rows["OBS"], partial=True)),
            "seal": dict(rows, OBS=dict(rows["OBS"], seal="other")),
            "missing": {"OBS": rows["OBS"]},
        }
        for name, bad in bad_rows.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    compare(
                        bad,
                        seal="seal",
                        activations=activations,
                        plans=case.plans,
                        verified=True,
                        same_recipe=True,
                        tolerance_ns=0,
                    )

        reused = dict(activations)
        reused["Q"] = (activations["OBS"][0], "activation-Q")
        with self.assertRaises(ValueError):
            compare(
                rows,
                seal="seal",
                activations=reused,
                plans=case.plans,
                verified=True,
                same_recipe=True,
                tolerance_ns=0,
            )
        with self.assertRaises(ValueError):
            self.invoke(case, rows, verified=1, tolerance_ns=0)

    def test_only_grouped_threshold_results_are_returned(self):
        case = self.fixture()
        result = self.invoke(case, tolerance_ns=1)
        self.assertEqual(set(result), {
            "relative_to_start", "relative_to_first_group"})
        for section in result.values():
            self.assertEqual(set(section), {"compare", "run_lag"})

        def leaves(value):
            if type(value) is dict:
                for inner in value.values():
                    yield from leaves(inner)
            elif type(value) is tuple:
                for inner in value:
                    yield from leaves(inner)
            else:
                yield value

        for value in leaves(result):
            self.assertIs(type(value), int)
        rendered = repr(result)
        for forbidden in (
                "a" * 32, "b" * 32, "container-", "activation-",
                "usage_samples", "chunk_ns", "start_ns", "tolerance_ns"):
            self.assertNotIn(forbidden, rendered)


if __name__ == "__main__":
    unittest.main()
