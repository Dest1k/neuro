"""Verify the synthetic r43 replay artifact even without the private source tree."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_finalstep as replay


class FinalStepTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "reports/r43-finalstep-20261219.json").read_bytes())
        self.examples = self.data["examples"]

    def test_original_replay_preserved(self):
        # Remove only the additions made after the independent replay.
        for key in ("delta_packets", "two_pending"):
            del self.data[key]
        for key in ("masked_error", "corrupt"):
            del self.examples[key]
        for case in self.examples.values():
            del case["string_matched"], case["num_nans_in_logits"]
        raw = (json.dumps(self.data, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "40c070ada645931e7f3886a4a00349cd8817f54807f48df1b3a6c0522d2a956c",
        )

    def test_two_cuts_and_false_success(self):
        good = self.examples["two_cuts"]
        self.assertEqual((good["raw"], good["scheduler_width"], good["frontend_width"]), (6, 4, 2))
        self.assertEqual((good["engine_reason"], good["queue_reason"]), ("length", "stop"))
        self.assertEqual(replay.classify(good), "string")
        for key in ("masked_error", "corrupt"):
            case = self.examples[key]
            self.assertEqual((case["queue_reason"], case["queue_width"]), ("stop", 2))
            with self.assertRaises(ValueError):
                replay.classify(case)
        self.assertEqual(self.examples["masked_error"]["engine_reason"], "error")
        self.assertGreater(self.examples["corrupt"]["num_nans_in_logits"], 0)
        for change in (
            {"num_nans_in_logits": False},
            {"queue_width": 1},
            {"string_matched": False},
            {"engine_reason": None},
            {"queue_reason": "length"},
            {"string_matched": 1},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.classify(good | change)

    def test_packets_and_stale_shares(self):
        self.assertEqual(
            self.data["delta_packets"], {"interval_1": [1, 2, 2, 1], "interval_4": [1, 4, 1]}
        )
        self.assertEqual(self.data["two_pending"], {"drop": [0, 0], "deliver": [2, 2]})
        for key in ("frontend_gone", "final_only_open", "cancel_removed", "preempt_drop"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay.classify(self.examples[key])

    def test_widths_are_counts_only(self):
        history = self.data["reconciliation"]
        rows = [replay.Row(**r) for r in history["sequence"]]
        self.assertEqual(replay.account(rows, 4, 9), history["totals"])
        self.assertEqual(
            history["totals"],
            {
                "widths": [1, 6, 2],
                "tokens": 9,
                "nonempty_groups": 3,
                "between_group_boundaries": 2,
                "inside_groups": 6,
            },
        )
        for invalid in (
            rows[1:],
            rows[:-1],
            rows[:-1] + [replace(rows[-1], outcome="error")],
            [rows[0], rows[2], rows[1], rows[3]],
        ):
            with self.assertRaises(ValueError):
                replay.account(invalid, 4, 9)

    def test_mismatch_refused_before_parsing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / replay.SCHED
            path.parent.mkdir(parents=True)
            path.write_bytes(b"pass\n")
            with (
                patch.object(replay.ast, "parse") as parse,
                self.assertRaisesRegex(ValueError, "source mismatch"),
            ):
                replay.read_snapshot(root)
            parse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
