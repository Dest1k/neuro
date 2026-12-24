"""Synthetic replay of a single delivered control in an isolated window."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from operator_cutover import audit_cutover, open_progress, service_accounting
from stage_reasons import stage_reasons
from window_budget import WindowPlan


class Replay(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(PROXY=7, APPGEN="a" * 32, floor=dict(revision=8),
                        last_seen=dict(at=5, admitted=10, completed=7, unknown=2, refused=0))
        lease = [60, 200]

        def sample(t, done, lost, active=0, pending=0):
            return dict(pid=7, generation="a" * 32, at=t, completed=done,
                        admitted=done + lost + active, active=active, pending=pending,
                        refused=int(t >= 80), unknown=lost, interval=lease if 60 <= t < 120 else None,
                        revision=8 + int(t >= 60) + int(t >= 120))

        first = sample(10, 7, 3, 1, 1)
        ready = sample(20, 8, 3, 2)
        launch = sample(30, 8, 4, 1)
        self.rows = {
            "ready-bound": dict(history=[first, ready]),
            "launch-bound": dict(history=[ready, launch]),
            "closed-bound": dict(history=[launch, sample(50, 8, 4, 1, 1)], first=sample(70, 8, 4, 2, 1)),
            "drained": dict(row=sample(80, 10, 4)),
            "baseline": dict(row=sample(90, 10, 4)),
            "before-body": dict(row=sample(100, 10, 4, 1)),
            "settled": dict(row=sample(110, 11, 4)),
            "success": dict(sealed=sample(115, 11, 4), opened=sample(121, 11, 5, 1, 1)),
            "restored": dict(before=sample(130, 12, 5), demand_gate=sample(135, 14, 5, 1),
                             gate=sample(140, 14, 6), new_demand=True),
        }

    def test_account18_handoff(self):
        floor = dict(revision=8, at=1, open=True, read_ns=1, admitted=9,
                     completed=7, active=1, pending=0, unknown=1, refused=0)

        def observed(at):
            return dict(floor, at=at, admitted=10, unknown=2)

        data = dict(begin=2, first=dict(left=observed(2), right=observed(3)),
                    second=dict(left=observed(4), right=observed(5)),
                    final=observed(6), end=7)
        gateway = (self.cfg["PROXY"], self.cfg["APPGEN"])
        latest = service_accounting(floor, data, prior_gateway=gateway, gateway=gateway)
        self.cfg.update(floor=floor, last_seen=latest["last_seen"])
        first = self.rows["ready-bound"]["history"][0]
        self.assertTrue(open_progress(data["final"], observed(8)))
        with self.assertRaises(ValueError):
            open_progress(self.cfg["last_seen"], observed(8))
        self.assertEqual(stage_reasons(first, 9, 11, floor, self.cfg["last_seen"]), [])
        result = audit_cutover(self.rows, self.cfg)
        self.assertEqual((result["since_prepare"], result["control_delivered"]), (2, 1))

        # A balanced return to the floor still loses the newly observed outcome.
        first.update(unknown=1, active=3)
        self.assertEqual(stage_reasons(first, 9, 11, floor, self.cfg["last_seen"]),
                         ["unknown_reset"])
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg)

    def test_accounting(self):
        self.assertEqual(audit_cutover(self.rows, self.cfg),
                         dict(historical=4, since_prepare=2, before_close=1, drained=2,
                              control_delivered=1, after_open=2))

    def test_planned_recovery_deadline_and_binding(self):
        self.cfg.update(operation="test", generation=3)
        plan = WindowPlan(operation="test", generation=3, start_ns=60, deadline_ns=230,
                          reserve_ns=50, drain_ns=30, lease_end_ns=200)
        proof = dict(operation="test", generation=3, requested_due_ns=180, timer_due_ns=180,
                     confirmed_ns=59, independent=True)
        armed = plan.arm(**proof)
        self.rows["restored"]["t"] = [0, 230]
        self.assertEqual(audit_cutover(self.rows, self.cfg, window=armed)["drained"], 2)
        for bad in (dict(operation="other"), dict(generation=4)):
            with self.assertRaises(AssertionError):
                audit_cutover(self.rows, self.cfg | bad, window=armed)
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg)
        self.rows["restored"]["t"][1] = 231
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg, window=armed)

    def test_replay_changed_timer_requires_new_gateway_revision(self):
        self.cfg.update(operation="test", generation=3)
        plan = WindowPlan(operation="test", generation=3, start_ns=60, deadline_ns=230,
                          reserve_ns=50, drain_ns=30, lease_end_ns=200)
        armed = plan.arm(operation="test", generation=3, requested_due_ns=180,
                         timer_due_ns=180, confirmed_ns=59, independent=True)
        changed = WindowPlan(operation="test", generation=3, start_ns=60, deadline_ns=330,
                             reserve_ns=50, drain_ns=50, lease_end_ns=300)
        extended = armed.extend(changed, operation="test", generation=3, requested_due_ns=280,
                                timer_due_ns=280, confirmed_ns=71, independent=True)
        old = self.rows["closed-bound"]["first"]
        row = dict(old, at=75, revision=10, interval=[60, 300])
        proof = dict(phase="draining", previous=old, row=row, begin_ns=73,
                     end_ns=77, verified_ns=78)
        for name in ("drained", "baseline", "before-body", "settled"):
            self.rows[name]["row"].update(revision=10, interval=[60, 300])
        self.rows["success"]["sealed"].update(revision=10, interval=[60, 300])
        self.rows["success"]["opened"].update(revision=11)
        for item in ("before", "demand_gate", "gate"):
            self.rows["restored"][item].update(revision=11)
        self.rows["restored"]["t"] = [0, 250]
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg, window=extended)
        self.rows["extensions"] = [proof]
        self.assertEqual(audit_cutover(self.rows, self.cfg, window=extended)["drained"], 2)
        for bad in (dict(row=dict(row, revision=11)), dict(verified_ns=90),
                    dict(row=dict(row, interval=[60, 200]))):
            with self.assertRaises(AssertionError):
                audit_cutover(self.rows | {"extensions": [proof | bad]}, self.cfg, window=extended)

    def test_only_live_edge_needed_for_history(self):
        expected = audit_cutover(self.rows, self.cfg)
        del self.rows["ready-bound"], self.rows["launch-bound"]
        self.rows["closed-bound"]["history"] = self.rows["closed-bound"]["history"][-1:]
        del self.rows["restored"]["new_demand"], self.rows["restored"]["demand_gate"]
        self.assertEqual(audit_cutover(self.rows, self.cfg), expected)
        self.rows["restored"]["gate"].update(completed=13, active=1)
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg)

    def test_ambiguous_cut_and_isolation(self):
        for name, field in (("closed-bound", "first"), ("drained", "row"),
                            ("baseline", "row"), ("settled", "row"), ("success", "sealed")):
            with self.subTest(name=name):
                copy = deepcopy(self.rows)
                row = copy[name][field]
                row["unknown"] += 1
                row["admitted"] += 1
                with self.assertRaises(AssertionError):
                    audit_cutover(copy, self.cfg)

    def test_history(self):
        for name, field, key, value in (
                ("drained", "row", "pending", 1), ("baseline", "row", "revision", 11),
                ("before-body", "row", "generation", "b" * 32), ("success", "opened", "pid", 9),
                ("restored", "gate", "refused", 0), ("success", "sealed", "at", 90),
                ("restored", "demand_gate", "active", 0), ("restored", "gate", "completed", True)):
            with self.subTest(name=name, key=key):
                copy = deepcopy(self.rows)
                copy[name][field][key] = value
                with self.assertRaises(AssertionError):
                    audit_cutover(copy, self.cfg)

    def test_boundary_gap(self):
        self.rows["closed-bound"]["first"]["at"] += 50_000_000
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg)

    def test_active_does_not_count_as_delivery(self):
        self.rows["settled"]["row"].update(completed=10, active=1)
        with self.assertRaises(AssertionError):
            audit_cutover(self.rows, self.cfg)


if __name__ == "__main__":
    unittest.main()
