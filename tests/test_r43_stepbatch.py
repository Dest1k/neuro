"""Portable checks for mixed-step evidence. No source snapshot or runtime required."""

import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepbatch as batch


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "reports/r43-stepbatch-20261219.json").read_bytes())

    def test_paired_projection_and_group_counts(self):
        r = self.report
        self.assertEqual(
            r["projection_sha256"],
            "c4c5e8b3581f67b760561750248ed1f917e21a32cc5063e4ba6f02c90ccc6724",
        )
        self.assertEqual((r["paired_batches"], len(r["calls"])), (9, 9))
        self.assertEqual((r["scheduled"], r["wrong_positional_joins"]), (12, 10))
        self.assertEqual(r["scheduler_groups"], {"7": 5, "2": 3, "13": 0})
        groups = r["processor_groups"]
        self.assertEqual(len(groups), 7)
        self.assertNotIn("gone", groups)
        self.assertIn("quiet", groups)
        effects = r["put_effects"]
        self.assertEqual(
            [t for _, t, k in effects if k == "packet"],
            ["active", "double", "string", "late", "tail", "eos"],
        )
        self.assertEqual(effects[-1], [2, "foreign", "error_packet"])

    def test_no_return_cannot_confirm_aborts(self):
        calls = self.report["calls"]
        self.assertEqual(calls["missing_native"]["native_clients"], [])
        self.assertFalse(calls["scheduler_failure"]["scheduler_returned"])
        self.assertEqual(calls["scheduler_failure"]["slices"], [])
        for case, expected in [
            ("after_put", [(5, False, None)]),
            ("split_before_failure", [(3, True, ["string"]), (2, False, None)]),
        ]:
            actual = [
                (c["size"], c["returned"], c["aborts"])
                for c in calls[case]["slices"]
                if c["client"] == 7
            ]
            self.assertEqual(actual, expected)
            evidence = self.report["failures"][case]
            self.assertEqual(evidence["before_propagation"]["active"], "packet")
            self.assertEqual(evidence["after_propagation"]["active"], "exception")
            self.assertEqual(evidence["after_propagation"]["late"], "packet")

    def test_slot_outcome_depends_on_shared_ownership(self):
        slots = self.report["slot_pairs"]
        for mode, post in [
            ("isolated", "packet"),
            ("shared", "exception"),
            ("shared_read", "exception"),
        ]:
            self.assertEqual(
                slots[mode],
                {
                    "processor_returned": True,
                    "put_returned": True,
                    "before": "packet",
                    "read_before_error": mode == "shared_read",
                    "after": post,
                },
            )
        self.assertEqual(
            slots["signal_failure"],
            {
                "processor_returned": False,
                "put_returned": False,
                "before": "packet",
                "read_before_error": False,
                "after": "exception",
            },
        )

    def test_detects_short_prefix_at_each_stage(self):
        # Both replay branches could truncate identically. Use a fixed external expectation.
        items = {
            "active": ((200, 201, 202, 203, 204), None, None),
            "double": ((500, 501), "stop", "fixture"),
            "string": ((800,), "stop", "fixture"),
            "late": ((1100, 1101, 9999), "stop", None),
            "tail": ((1200, 1201), None, None),
        }
        for stage in (None, "make", "put", "get"):
            trace, read = [], {}
            for tag, (ids, finish, stop) in items.items():

                def tokens(at, stage=stage, tag=tag, ids=ids):
                    return ids[:1] if stage == at and tag == "double" else ids

                trace.append((tag, "make", tokens("make"), finish, stop))
                trace.append((tag, "put", ("packet", tag, tokens("put"), finish, stop)))
                read[tag] = ("packet", tag, tokens("get"), finish, stop)
            if stage is None:
                batch.check_packets(7, trace, read, None)
            else:
                with self.subTest(stage=stage), self.assertRaises(AssertionError) as err:
                    batch.check_packets(7, trace, read, None)
                self.assertEqual(err.exception.args[0], (stage, 7, "double"))

    def test_groups_require_matching_client_width_and_unique_source(self):
        source = {"tag": "double", "m": 6, "s": 4, "reason": "length"}
        front = {
            "tag": "double",
            "seen": 4,
            "f": 2,
            "original": "length",
            "final": "stop",
            "matched": True,
        }
        note = {
            "engine": {"clients": {7: {"groups": [source]}}},
            "calls": [{"client": 7, "groups": [front]}],
        }
        self.assertEqual(batch.groups(note)["double"], (7, 6, 4, 4, 2, "length", "stop", True))
        for bad in ({"seen": 5}, {"f": 0}, {"f": 5}, {"original": None}, {"tag": "foreign"}):
            with self.subTest(bad=bad), patch.dict(front, bad), self.assertRaises(AssertionError):
                batch.groups(note)
        with patch.dict(note["calls"][0], client=2), self.assertRaises(AssertionError):
            batch.groups(note)
        for group in (note["engine"]["clients"][7]["groups"], note["calls"][0]["groups"]):
            group.append(deepcopy(group[0]))
            with self.assertRaises(AssertionError):
                batch.groups(note)
            group.pop()

    def test_exactly_one_clock_per_scheduler_return(self):
        clock = Mock(return_value=72)
        tags = ("missing", "b", "a")
        req = NS(client_index=7, is_finished=lambda: False, num_stale_output_tokens=0)
        runner = NS(sampled_token_ids=[[11, 12], [13]], req_id_to_index={"a": 0, "b": 1})
        rows = [
            NS(request_id=t, new_token_ids=[v], finish_reason=None)
            for t, v in (("b", 13), ("a", 11))
        ]

        def finish(*args):
            runner.sampled_token_ids[0].pop()
            return {7: NS(outputs=rows)}

        sched = NS(requests={"a": req, "b": req}, update_from_output=finish)
        note = {}
        batch.engine(note, sched, NS(num_scheduled_tokens=tags), runner, clock)
        clock.assert_called_once_with()
        self.assertIsNone(note["inputs"]["missing"]["m"])
        self.assertEqual(note["return_ns"], 72)
        self.assertIsNone(note["clients"][7]["native_s"])
        self.assertEqual(
            note["clients"][7]["groups"],
            [
                {"tag": "b", "m": 1, "s": 1, "reason": None},
                {"tag": "a", "m": 2, "s": 1, "reason": None},
            ],
        )

    def test_failed_calls_get_no_time(self):
        clock = Mock()
        err = RuntimeError("no return")
        proc = NS(request_states={}, process_outputs=Mock(side_effect=err))
        sched = NS(update_from_output=Mock(side_effect=err))
        note = {}
        with self.assertRaises(RuntimeError) as caught:
            batch.engine(note, sched, NS(num_scheduled_tokens=[]), NS(sampled_token_ids=[]), clock)
        self.assertIs(caught.exception, err)
        self.assertIsNone(note["return_ns"])
        call = {}
        with self.assertRaises(RuntimeError) as caught:
            batch.processor(call, 7, proc, [], None, clock)
        self.assertIs(caught.exception, err)
        self.assertIsNone(call["return_ns"])
        self.assertIsNone(call["returned_aborts"])
        self.assertIsNone(call["groups"])
        clock.assert_not_called()

    def test_put_failure_after_write_is_not_a_return(self):
        effects, slot = [], []

        def write(value):
            slot.append(value)
            raise RuntimeError("signal")

        tap = batch.PutTap(7, "double", NS(put=write), effects)
        # This branch needs no runtime packet class.
        value = RuntimeError("producer")
        with self.assertRaisesRegex(RuntimeError, "signal"):
            tap.put(value)
        self.assertEqual(slot, [value])
        self.assertEqual(effects, [])


if __name__ == "__main__":
    unittest.main()
