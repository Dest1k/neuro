# SPDX-License-Identifier: MIT
"""Check six saved outcomes and synthetic clock bindings without loading the lab."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.live19.window_budget import WindowPlan


LAB = Path(__file__).with_name("return_lab")
NS = 10**9


class Joined(unittest.TestCase):
    def test_recorded_cases(self):
        data = json.loads((LAB / "joined-relative.json").read_bytes())
        self.assertIs(data["only_isolated_checkout"], True)
        self.assertIs(data["network_isolation_simulated"], True)
        self.assertIs(data["live_service_switched"], False)
        summary = data["summary"]
        self.assertIs(summary["production_recovery_verified"], False)
        self.assertIs(summary["new_gateway_active"], False)
        # Initial phase, last accepted gateway revision, committed timer revision.
        expected = {
            "active": ("draining", 2, 1),
            "idle": ("idle", 2, 1),
            "late": ("idle", 1, 0),
            "stale": ("idle", 1, 0),
            "uncertain": ("idle", 1, 0),
            "revoked": ("idle", 2, 0),
        }
        rows = data["rows"]
        self.assertEqual(len(rows), len(expected))
        self.assertEqual(summary["joined_cases"], len(rows))
        self.assertEqual({row["mode"] for row in rows}, set(expected))
        self.assertEqual(summary["applied_modes"], sorted(r["mode"] for r in rows if r["applied"]))
        for row in rows:
            mode = row["mode"]
            with self.subTest(mode=mode):
                phase, seen, applied = expected[mode]
                self.assertIs(row["guest_marker"], True)
                self.assertIs(row["inactive"], True)
                self.assertEqual((row["phase"], row["before"], row["seen"]), (phase, 1, seen))
                self.assertEqual(row["completed"], int(mode == "active"))
                self.assertEqual(row["applied"], applied)
                self.assertEqual(row["cause"], "return" if applied else "loss")
                duration, reserve = (1200, 180) if applied else (600, 100)
                self.assertEqual(row["due_ns"], (duration - reserve) * NS)
                self.assertTrue(0 < row["gap_ns"] < 50_000_000)
        offsets = [row["after_ready_ns"] for row in rows]
        self.assertEqual((min(offsets), max(offsets)), (259142, 340028))

    def test_sources_and_plan_parameters(self):
        # Read syntax and digest only. Never import either operator script.
        for name, pin in (
            ("join.py", "6f91105386144f156cf1946c4053c43c57072c3c00ee7793b759776314b44330"),
            ("joined.py", "fff5268acfceb9aac0064007b7cff66a4cc3c322122f393d648971c71d669098"),
        ):
            source = (LAB / name).read_bytes()
            self.assertEqual(sha256(source).hexdigest(), pin)
            tree = ast.parse(source)
            if name == "joined.py":
                cases = [tuple(ast.literal_eval(a) for a in n.args)
                         for n in ast.walk(tree) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name) and n.func.id == "plan"]
                self.assertEqual(sorted(cases), [(600, 100), (1200, 180)])

    def test_synthetic_clock_binding(self):
        # Relative observations cannot recover the absolute confirmation stamps.
        origin = 10 * NS

        def plan(duration, reserve):
            end = origin + duration * NS
            return WindowPlan(operation="example", generation=1, start_ns=origin,
                              deadline_ns=end, reserve_ns=reserve * NS,
                              lease_end_ns=end, drain_ns=55 * NS)

        def evidence(offset, stamp):
            return dict(operation="example", generation=1, independent=True,
                        timer_due_ns=origin + offset * NS,
                        requested_due_ns=origin + offset * NS, confirmed_ns=stamp)

        old = plan(600, 100).arm(**evidence(500, origin - 1))
        new = plan(1200, 180)
        proof = evidence(1020, origin + 1)
        self.assertIs(old.extend(new, **proof).previous, old)
        for change in (dict(confirmed_ns=old.timer_due_ns), dict(confirmed_ns=origin - 1),
                       dict(timer_due_ns=1020 * NS), dict(generation=2), dict(independent=False),
                       dict(timer_due_ns=origin + 1020 * NS + 1,
                            requested_due_ns=origin + 1020 * NS + 1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                old.extend(new, **{**proof, **change})


if __name__ == "__main__":
    unittest.main()
