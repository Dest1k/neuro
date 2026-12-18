"""Portable checks of the local collector-to-generator evidence."""

import asyncio
import copy
import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepyield as sy

K = "local-1234abcd"
FIRST = [None, [11, 12], False]
STOP = ["stop", [21, 22, 23], True]
ABORT = ["abort", [], True]


class YieldEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((ROOT / "reports/r43-stepyield-20261219.json").read_bytes())
        cls.normal = report["ordinary"]
        cls.failed = report["failed_abort"]

    def test_exact_original_series(self):
        raw = (json.dumps(self.normal, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "da5324fa1233a2675247f2a5e5945785d6559ea876fa01d70c1fd8b3e42940e3",
        )

    def test_initial_wait_and_cleanup(self):
        self.assertEqual((len(self.normal), len(self.failed)), (12, 7))
        for row in [*self.normal.values(), *self.failed.values()]:
            self.assertEqual(
                row["events"][:7],
                [
                    ["registered", K],
                    ["nowait", None],
                    ["wait"],
                    ["confirmed_wait"],
                    ["put", FIRST, "previous", None],
                    ["wait_return", FIRST],
                    ["yield", FIRST],
                ],
            )
            closes = [e for e in row["events"] if e[0] == "close"]
            self.assertEqual(closes, [["close", row["slot"], row["slot"] is not None]])
            self.assertEqual(row["ready"], row["slot"] is not None)
            self.assertEqual(row["extra_tasks"], int(row["handler"] == "waiting"))
            self.assertEqual(row["extra_after_fixture_cleanup"], 0)

    def test_exhaustion_and_close_after_stop(self):
        for name, read in (("exhaust_nowait", "nowait"), ("exhaust_wait", "wait_return")):
            row = self.normal[name]
            self.assertEqual(row["abort"], [])
            self.assertEqual(row["sink"], [])
            self.assertEqual(row["yielded"], [FIRST, STOP])
            self.assertEqual(
                row["events"][-4:],
                [[read, STOP], ["yield", STOP], ["close", None, False], ["exhausted"]],
            )
        closed = self.normal["close_final"]
        self.assertEqual(closed["yielded"], [FIRST, STOP])
        self.assertEqual(closed["abort"], [[K, True]])
        self.assertEqual(closed["sink"], [[]])
        self.assertIsNone(closed["slot"])

    def test_close_or_cancel_with_or_without_unread_stop(self):
        for close, cancel, selected, slot in (
            ("close_first", "cancel_wait", [K], ABORT),
            ("close_first_final_queued", "cancel_ready", [], STOP),
        ):
            for mode in (close, cancel):
                row = self.normal[mode]
                self.assertEqual(row["yielded"], [FIRST])
                self.assertEqual(row["sink"], [selected])
                self.assertEqual(row["abort"], [[K, True]])
                self.assertEqual(row["slot"], slot)
                self.assertEqual(row["registered"], [])
            self.assertEqual(self.normal[cancel]["events"][-1], ["reader_cancelled"])

    def test_unread_error_and_already_completed_request(self):
        for name, read in (("replace_nowait", "nowait_raise"), ("replace_wait", "wait_raise")):
            row = self.normal[name]
            self.assertIn(["put", "RuntimeError", "previous", [None, [21], False]], row["events"])
            self.assertIn([read, "RuntimeError"], row["events"])
            self.assertEqual(row["events"][-1], ["raised", "EngineGenerateError"])
            self.assertEqual(row["slot"], ABORT)
        after = self.normal["error_after_final"]
        self.assertEqual(after["yielded"], [FIRST, STOP])
        self.assertEqual(after["handler"], "returned")
        self.assertFalse(after["registered"])
        dead = self.normal["dead_wait"]
        self.assertEqual(dead["registered"], [K])
        self.assertEqual(dead["events"][-1], ["raised", "EngineDeadError"])
        self.assertEqual(dead["abort"], [])

    def test_marker_is_consumed_without_yield(self):
        row = self.normal["marker_control"]
        self.assertEqual(row["yielded"], [FIRST])
        self.assertIn(["nowait", "STREAM_FINISHED"], row["events"])
        self.assertEqual(row["events"][-1], ["exhausted"])

    def test_abort_failure_is_visible_even_with_empty_selection(self):
        causes = {
            "cancel_wait": "CancelledError",
            "cancel_ready": "CancelledError",
            "close_first": "GeneratorExit",
            "close_final": "GeneratorExit",
            "close_first_final_queued": "GeneratorExit",
            "replace_wait": "RuntimeError",
            "replace_nowait": "RuntimeError",
        }
        self.assertEqual(set(self.failed), set(causes))
        for mode, cause in causes.items():
            with self.subTest(mode=mode):
                ordinary, failed = self.normal[mode], self.failed[mode]
                self.assertEqual(failed["error"], "AbortFailure")
                self.assertEqual(failed["context"], cause)
                self.assertEqual(failed["events"][-1], ["transfer_error", "AbortFailure", cause])
                trace = ordinary["events"]
                end = next(i for i, event in enumerate(trace) if event[0] == "close")
                self.assertEqual(failed["events"][:-1], trace[: end + 1])
                for key in ordinary.keys() - {"events"}:
                    self.assertEqual(failed[key], ordinary[key])


class HarnessChecks(unittest.TestCase):
    def test_retained_object_and_snapshot(self):
        packet = sy.Packet(
            request_id="local",
            finished=True,
            prompt_token_ids=[7],
            outputs=[NS(finish_reason="stop", token_ids=[21, 22, 23])],
        )
        signal = asyncio.Event()
        signal.set()
        q = NS(output=packet, ready=signal)
        trial = NS(q=q, puts=[packet], saved_at_cancel=packet, taps=True)
        sy.check_slot(trial, "cancel_ready", sy.FINAL)
        q.output = copy.copy(packet)
        with self.assertRaises(AssertionError):
            sy.check_slot(trial, "cancel_ready", sy.FINAL)
        trial.saved_at_cancel = q.output
        with self.assertRaises(AssertionError):
            sy.check_slot(trial, "cancel_ready", sy.FINAL)
        q.output = trial.saved_at_cancel = packet
        packet.prompt_token_ids = None
        with self.assertRaises(AssertionError):
            sy.check_slot(trial, "cancel_ready", sy.FINAL)
        packet.prompt_token_ids = [7]
        packet.outputs[0].token_ids[0] = 0
        with self.assertRaises(AssertionError):
            sy.check_slot(trial, "cancel_ready", sy.FINAL)

    def test_substitute_error_rejected_after_stop(self):
        original = RuntimeError()
        trial = NS(handler_errors=[original], source_error=original)
        sy.check_handler_error(trial)
        for errors in ([], [RuntimeError()], [ValueError()], [original, original]):
            trial.handler_errors = errors
            with self.assertRaises(AssertionError):
                sy.check_handler_error(trial)

    def test_context_must_preserve_source_identity(self):
        fault = sy.AbortFailure()
        source = RuntimeError()
        trial = NS(failure=fault, source_error=source, log=[])
        fault.__context__ = RuntimeError()
        with self.assertRaises(AssertionError):
            sy.check_failure(trial, "replace_nowait", fault, [])
        fault.__context__ = source
        self.assertEqual(sy.check_failure(trial, "replace_nowait", fault, []), "RuntimeError")

    def test_wrong_order_in_fault_trace_rejected(self):
        events = [("abort", K, True), ("sink", []), ("close", None, False)]
        fault = ("transfer_error", "AbortFailure", "GeneratorExit")
        failed = {"context": "GeneratorExit", "error": "AbortFailure", "events": [*events, fault]}
        sy.check_pair("close_final", {"events": events}, failed)
        failed["events"][0:2] = reversed(failed["events"][0:2])
        with self.assertRaises(AssertionError):
            sy.check_pair("close_final", {"events": events}, failed)

    def test_mismatch_refused_before_execution(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / "v1" / "engine"
            d.mkdir(parents=True)
            (d / "__init__.py").write_bytes(b"invalid (")
            with self.assertRaisesRegex(ValueError, "r43 source mismatch"):
                sy.sk.load_snapshot(Path(tmp), generation=True)


if __name__ == "__main__":
    unittest.main()
