"""Executable SERIAL90 integration example with existing public primitives."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64"), str(ROOT / "tools")]
from control_slot import ControlSlot
from inference_control import Policy, RequestGate
from phases import Phases
from serial90 import SerialControls, idle_metrics, two_request_plan
from test_account68 import Feed

PID, GEN = 42, "a" * 32


class Harness:
    def __init__(self):
        self.plan = two_request_plan()
        self.feed = Feed()
        self.phases = Phases.from_floor(PID, GEN, self.feed, **self.feed.baseline(),
                                        cohort_plan=self.plan)
        assert self.feed.close(self.phases) == "idle"
        assert self.phases.step("headers") == "headers"
        self.actions = []
        self.gate = RequestGate(self.publish, Policy(), clock=lambda: 0)
        self.serial = SerialControls(self.phases, ControlSlot(), self.feed.admission,
                                     self.gate, lease=self.feed.interval,
                                     marker=object())
        self.events = []

    def publish(self, action, epoch, sample):
        self.actions.append(action)

    def run(self, rid, gateway_first=False):
        self.serial.run_client(
            rid,
            after_100=lambda value: self.events.append(("100", value)) or True,
            hold=lambda value: self.events.append(("hold", value)) or True,
            send_body=lambda value: self.events.append(("body", value)),
            response=lambda value: self.serial.report(value),
            gateway_first=gateway_first,
        )

    def finish(self):
        return self.serial.finish_group(engine_idle=lambda: True,
                                        read_metrics=idle_metrics)

    def positive(self):
        return [action for action in self.actions if action.permille]


class Serial90(unittest.TestCase):
    def test_two_clients_share_hold_and_resume_once_after_common_idle(self):
        harness = Harness()
        first, second = (entry["rid"] for entry in harness.plan)
        harness.run(first, gateway_first=True)
        self.assertEqual(harness.phases.phase, "finishing")
        self.assertEqual(harness.positive(), [])
        harness.run(second)
        self.assertEqual(harness.finish().reason, "idle")
        self.assertEqual(harness.phases.phase, "settled")
        self.assertEqual([action.reason for action in harness.positive()], ["idle"])
        bodies = [event for event in harness.events if event[0] == "body"]
        self.assertEqual(bodies, [("body", first), ("body", second)])
        self.assertEqual([event[0] for event in harness.events if event[0] == "hold"],
                         ["hold", "hold"])

    def test_second_response_break_has_no_common_resume(self):
        harness = Harness()
        first, second = (entry["rid"] for entry in harness.plan)
        harness.run(first)

        def broken(rid):
            raise EOFError("synthetic second response break")

        with self.assertRaises(EOFError):
            harness.serial.run_client(
                second,
                after_100=lambda value: True,
                hold=lambda value: True,
                send_body=lambda value: None,
                response=broken,
            )
        with self.assertRaises(ValueError):
            harness.finish()
        self.assertEqual(harness.positive(), [])

    def test_extra_request_prevents_group_close_and_positive_grant(self):
        harness = Harness()
        for entry in harness.plan:
            harness.run(entry["rid"])
        harness.gate.arrive()
        with self.assertRaises(ValueError):
            harness.finish()
        self.assertEqual(harness.positive(), [])

    def test_preresponse_failure_disconnects_and_cleans_only_safe_state(self):
        harness = Harness()
        rid = harness.plan[0]["rid"]
        with self.assertRaises(ValueError):
            harness.serial.run_client(
                rid,
                after_100=lambda value: True,
                hold=lambda value: False,
                send_body=lambda value: None,
                response=lambda value: None,
            )
        self.assertFalse(harness.gate._open or harness.gate._pending or harness.gate._uncertain)
        self.assertFalse(harness.feed.admission.live)
        self.assertEqual(harness.feed.admission.unknown, 1)
        self.assertEqual(harness.positive(), [])

        harness = Harness()
        with self.assertRaises(UnicodeEncodeError):
            harness.serial.run_client(
                "é",
                after_100=lambda value: True,
                hold=lambda value: True,
                send_body=lambda value: None,
                response=lambda value: None,
            )
        self.assertFalse(harness.gate._open or harness.gate._pending or harness.gate._uncertain)
        self.assertFalse(harness.feed.admission.live)
        self.assertEqual(harness.feed.admission.unknown, 0)
        self.assertEqual(harness.positive(), [])


if __name__ == "__main__":
    unittest.main()
