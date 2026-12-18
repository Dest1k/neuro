"""Frozen four-process trace only. Corrupt copies in memory, never launch the fixture."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from experiments.gb202.gapwire import analyze, load

ARCHIVE = ROOT / "docs" / "gb202-gap-wire-20261218"


class GapWire(unittest.TestCase):
    def setUp(self):
        self.group, self.sources = load(ARCHIVE)
        self.child = self.sources["0"][0]
        self.last = self.group["drains"][-1]
        self.slow = self.sources["3"][0]
        self.cancel = self.slow["cancelled"][0]

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            analyze(self.group, self.sources)

    def test_partial_return(self):
        summary, reports = analyze(self.group, self.sources)
        self.assertEqual(summary["gaps_ns"], [121477296, 182044495, 432078600])
        self.assertEqual(summary["grant_from_end_ns"], 366478994)
        self.assertEqual(
            summary["done_from_end_ns"], [368471697, 368186996, 368215497, None]
        )
        self.assertEqual(summary["delta_tiles"], [61440, 61440, 61440, 0])
        self.assertEqual(summary["cancel_after_receipt_ns"], {"3": 65760607})
        self.assertEqual(summary["through_to_shutdown_ns"], 10620716)
        self.assertEqual(summary["max_sample_gaps_ns"], [81003731, 81256431])
        for r in reports:
            self.assertEqual([x["samples"] for x in r["holds"]], [14, 3])
            self.assertEqual([x["state"] for x in r["windows"][:2]], ["no_grant"] * 2)
            self.assertEqual(r["windows"][-1]["state"], "open")

    def test_two_independent_orders(self):
        summary, _ = analyze(self.group, self.sources)
        times = summary["requests"]
        self.assertEqual([x["seq"] for x in times], [9, 12, 16, 24])
        self.assertEqual([x["ack"]["first_slot"] for x in times], [2, 0, 1, 0])
        self.assertEqual([x["read"]["first_slot"] for x in times], [2, 2, 2, 2])
        self.assertEqual(
            [max(x["ack"]["by_slot_ns"]) for x in times],
            [453001, 542001, 1163402, 582201],
        )
        self.assertEqual(
            [max(x["read"]["by_slot_ns"]) for x in times],
            [573401, 1014602, 1361502, 689001],
        )
        self.assertEqual(times[-1]["ack"]["span_ns"], 311301)
        self.assertEqual(times[-1]["read"]["span_ns"], 235600)

    def test_receipt_after_completion(self):
        self.child["inputs"][22][1] = self.child["completions"][1][3] + 1
        self.reject("wrong completion timing")

    def test_receipt_after_cancellation(self):
        self.slow["inputs"][22][1] = self.cancel["cancel_ns"] + 1
        self.reject("wrong cancellation")

    def test_warmup_counted_twice(self):
        self.child["completions"][1] = self.child["completions"][0].copy()
        self.reject("wrong completion sequence")

    def test_missing_work_not_zero(self):
        self.child["completions"].pop()
        self.reject("wrong completion sequence")

    def test_missing_cancel_not_zero(self):
        self.slow["cancelled"].clear()
        self.reject("wrong cancellation count")

    def test_only_delayed_worker_can_cancel(self):
        self.child["cancelled"].append(self.cancel.copy())
        self.reject("wrong cancellation count")

    def test_no_double_cancel(self):
        self.slow["cancelled"].append(self.cancel.copy())
        self.reject("wrong cancellation count")

    def test_wrong_submit_in_child(self):
        self.child["completions"][1][2] += 1
        self.reject("wrong HOLD snapshot")

    def test_partial_tile_count(self):
        self.child["completions"][1][4] -= 1
        self.reject("tiles")

    def test_extra_completion(self):
        self.child["completions"].append(self.child["completions"][1])
        self.reject("unmatched records")

    def test_cancellation_after_ack(self):
        self.cancel["cancel_ns"] = self.last["reads"]["3"]["read_ns"]
        self.reject("cancellation after ACK")

    def test_wrong_later_hold(self):
        self.cancel["hold_seq"] += 1
        self.reject("wrong cancellation")

    def test_read_before_observer(self):
        self.last["reads"]["1"]["read_ns"] = self.last["observe_begin_ns"] - 1
        self.reject("read outside observer")

    def test_swapped_read(self):
        self.last["reads"]["0"] = self.last["reads"]["1"]
        self.reject("wrong drain read")

    def test_unfinished_line(self):
        self.last["reads"]["1"]["end_offset"] -= 1
        self.reject("incomplete drain read")

    def test_missing_fourth_read(self):
        self.last["reads"].pop("3")
        self.reject("wrong request binding")

    def test_conflicting_projection(self):
        self.group["frames"][-3]["sequences"]["0"] += 1
        self.reject("incomplete broadcast")

    def test_overlap_between_serial_writes(self):
        writes = self.group["frames"][-3]["writes"]
        writes["2"][0] = writes["1"][1] - 1
        self.reject("unordered writes")

    def test_duplicate_generation(self):
        workers = self.group["workers"]
        workers["0"]["generation"] = workers["1"]["generation"]
        self.reject("duplicate worker")

    def test_swapped_child(self):
        self.sources["1"] = self.sources["2"]
        self.reject("wrong child")

    def test_wrong_pid(self):
        self.child["identity"][1] += 1
        self.reject("wrong child")

    def test_wrong_output_digest(self):
        self.group["workers"]["3"]["sha256"] = "0" * 64
        self.reject("changed output")

    def test_wrong_heartbeat(self):
        child, wire, raw, err = self.sources["0"]
        self.sources["0"] = child, wire.replace(b" 23 1000 0", b" 23 0 0"), raw, err
        self.reject("wrong command")

    def test_shifted_horizon(self):
        self.group["through_ns"] = self.group["pipe_shutdown_ns"]
        self.reject("invalid capture horizon")

    def test_prefix_spills_into_eof(self):
        self.group["lengths"]["2"] += 1
        self.reject("unexpected closure")

    def test_failed_or_unreaped(self):
        worker = self.group["workers"]["0"]
        for key, bad in (("forced", True), ("exit", 1), ("reaped", False)):
            with self.subTest(key=key):
                original = worker[key]
                worker[key] = bad
                self.reject("unclean exit")
                worker[key] = original


if __name__ == "__main__":
    unittest.main()
