"""Portable checks of the offline r43 abort evidence and its test doubles."""

import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepdequeue as replay


class DequeueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "reports/r43-stepdequeue-20261219.json").read_bytes())

    def test_original_sixteen_cases_preserved(self):
        initial = self.report.copy()
        del initial["between_writes"]
        raw = (json.dumps(initial, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "f785ee64623b46bce68235958cd7777d22da4d8b54bf99bf876a7320cef3af91",
        )

    def test_groups_and_changes(self):
        self.assertEqual(self.report["mixed_variants"], 8)
        self.assertTrue(self.report["late_rows_with_and_without_equal"])
        for order in ("input", "fast"):
            for mode in ("direct", "deferred"):
                profile = self.report["profiles"][order + "_" + mode]
                calls = profile["abort_calls"]
                sizes = [6, 3, 9] if order == "input" else [9, 6, 3]
                self.assertEqual([len(c["received"]) for c in calls], sizes)
                self.assertEqual(
                    [c["changed"] for c in calls], [["active", "held", "remote"], [], []]
                )
                self.assertEqual(profile["after_first"], profile["after_empty"])
                self.assertEqual(profile["peer_outputs"], 2)
                self.assertEqual(profile["held_counter"], 0)
                self.assertEqual(profile["detached_active_counter"], 3)
                ops = profile["calls_by_request"]["active"]
                if mode == "deferred":
                    fence = 1 if order == "input" else 2
                    self.assertEqual(ops[-2], ["manager.pop", fence, 0])
                    self.assertEqual(
                        ops[-1], ["pool.free_blocks", 2, fence, ["active.b", "active.a"]]
                    )
                else:
                    self.assertEqual(ops[-1], ["manager.free", 0, 0])

    def test_fence_is_lower_bound(self):
        self.assertEqual(
            self.report["fixed_frontier_both_orders"][-1],
            ["pool.free_blocks", "active", 2, 2, ["active.b", "active.a"]],
        )
        self.assertEqual(
            self.report["blocked_head"],
            {"fences": [2, 1], "pool_calls": [["copy", 2], ["active", 2]]},
        )

    def test_stale_accounting(self):
        stale = self.report["stale"]
        self.assertEqual(stale["before"], [3, 3])
        self.assertEqual(stale["after_abort"], [3, 3])
        self.assertEqual(stale["after_late"], [0, 0])
        self.assertEqual(stale["extra_output_from_held"], 0)

    def test_reads_between_producer_writes(self):
        cases = self.report["between_writes"]
        self.assertEqual(len(cases), 5)
        for name, target, pending, immediate, changes in [
            ("active_fast", None, 0, [["active"]], [["active"], []]),
            ("active_input", "RUNNING", 1, [], [["active"], []]),
            ("after_drain", "RUNNING", 1, [], [["active"], []]),
            ("pending_add", None, 0, [[]], [[], ["new"]]),
            ("idle", None, 0, [], [[]]),
        ]:
            with self.subTest(case=name):
                self.assertEqual(
                    cases[name]["between"],
                    {
                        "target": target,
                        "pending_fast": pending,
                        "pending_input": int(name == "pending_add"),
                        "changed": immediate,
                        "manager_frees": int(name == "active_fast"),
                    },
                )
                self.assertEqual(cases[name]["changed"], changes)
                self.assertEqual(cases[name]["manager_frees"], int(name != "idle"))
                reads = {"idle": [], "after_drain": ["active", "peer"]}.get(name, ["peer"])
                self.assertEqual(cases[name]["first_step_row_reads"], reads)

    def test_same_queue_snapshot_different_row_access(self):
        cases = self.report["between_writes"]
        early, late = cases["active_input"], cases["after_drain"]
        self.assertEqual(early["between"], late["between"])
        self.assertNotEqual(early["first_step_row_reads"], late["first_step_row_reads"])

    def test_output_before_late_abort_and_notice_on_next_step(self):
        cases = self.report["between_writes"]
        only_peer = {"packets": [[1, "peer", 1]], "finished": [[0, "active"]]}
        for case in ("active_fast", "active_input"):
            self.assertEqual(cases[case]["output_queue"], [only_peer])
        self.assertEqual(
            cases["after_drain"]["output_queue"],
            [
                {"packets": [[0, "active", 1], [1, "peer", 1]], "finished": []},
                only_peer,
            ],
        )
        self.assertEqual(
            cases["pending_add"]["output_queue"], [{"packets": [[1, "peer", 1]], "finished": []}]
        )
        self.assertEqual(cases["idle"]["output_queue"], [{"packets": [], "finished": []}])

    def test_delivery_checks_packet_and_notice_owners(self):
        row = NS(request_id="peer", new_token_ids=[41])
        notice = NS(finished_requests={"active"})
        packet = NS(outputs=[row])

        def verify(out):
            return replay.check_delivery(out, [(1, "peer", [41])], [(0, ["active"])])

        self.assertEqual(verify({0: notice, 1: packet}), 1)
        for out in [
            {0: NS(outputs=[row], finished_requests={"active"}), 1: NS(outputs=[])},
            {0: notice, 1: NS(outputs=[row], finished_requests={"active"})},
            {0: notice, 1: NS(outputs=[row, row])},
            {1: packet},
            {0: notice, 1: packet, 2: NS()},
        ]:
            with self.assertRaises(AssertionError):
                verify(out)

    def test_identical_key_does_not_identify_object(self):
        memory = replay.Memory(NS(sched_step_seq=0, processed_step_seq=0))
        first, second = NS(request_id="same"), NS(request_id="same")
        memory.free(first)
        memory.free(first)
        with self.assertRaises(AssertionError):
            memory.check_free_order(first, second)
        self.assertTrue(self.report["forced_key_reuse"]["distinct_objects"])

    def test_block_reference_is_independent(self):
        memory = replay.Memory(NS(sched_step_seq=2, processed_step_seq=2))
        blocks = memory.pop_blocks_for_free(NS(request_id="active"))
        blocks.pop()
        for bad in [
            blocks,
            [],
            ["active.a", "active.b"],
            ["active.a", "active.a"],
            ["other.b", "other.a"],
        ]:
            with self.assertRaises(AssertionError):
                memory.free_blocks(bad)
        memory.free_blocks(["active.b", "active.a"])
        self.assertFalse(memory.pending)
        with self.assertRaises(AssertionError):
            memory.free_blocks(["active.b", "active.a"])

    def test_snapshot_rejected_before_parsing(self):
        with TemporaryDirectory() as d:
            path = Path(d) / replay.CORE
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic invalid source !")
            with self.assertRaisesRegex(ValueError, "r43 source mismatch"):
                replay.load_snapshot(Path(d))


if __name__ == "__main__":
    unittest.main()
