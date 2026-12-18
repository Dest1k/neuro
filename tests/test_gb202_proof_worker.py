"""Preserve proof-worker pairing and reject invalid time or result attribution."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.proofwork_cpu import check, summary


class ProofWorkerTest(unittest.TestCase):
    def setUp(self):
        self.rows = summary.read_table(summary.DATA / "measurements.csv")
        self.scenarios = summary.read_table(summary.DATA / "scenarios.csv")

    def test_baseline(self):
        result = summary.summarize(self.rows, self.scenarios)
        self.assertEqual((result["pairs"], result["eligible"]), (14, 10))
        self.assertEqual(
            result["original"],
            {"calls": 76, "accepted": 63, "cancelled": 4, "fatal": 9, "unknown": 0},
        )
        self.assertEqual(result["reclaim_end"]["faster"], 10)
        self.assertEqual(result["reclaim_end"]["delta_ns"], -11484812.5)
        self.assertEqual(result["ack"]["faster"], 5)
        self.assertEqual(result["ack"]["delta_ns"], -728850.5)
        self.assertGreater(result["ack"]["minimum_ns"], 5000000)
        tail = result["after_reclaim"]
        self.assertEqual(tail["wait_for_verdict_ns"], 10262762)
        self.assertEqual(tail["verdict_to_ack_ns"], 162200)
        self.assertEqual(tail["ack_to_flush_ns"], 19200)
        self.assertEqual(tail["first_verdict_ns"], 7021208)
        self.assertAlmostEqual(tail["wait_share"], 0.98655925)

    def test_no_early_ack_or_unpaired_proof(self):
        for key, value in [
            ("ack", str(int(self.rows[1]["verify_end"]) - 1)),
            ("read", "-1"),
            ("reclaim_end", "-100000000"),
            ("mode", "0"),
            ("renew", "1"),
            ("proof_sha256", "f" * 64),
        ]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                altered = list(self.rows)
                altered[1] = dict(altered[1], **{key: value})
                summary.summarize(altered, self.scenarios)

    def test_no_duplicate_or_omitted_results(self):
        for key, value in [
            ("accepted", "2"),
            ("unknown", "1"),
            ("next", "0"),
            ("calls", "2"),
        ]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                changed = list(self.scenarios)
                changed[0] = dict(changed[0], **{key: value})
                summary.summarize(self.rows, changed)
        with self.assertRaises(ValueError):
            summary.summarize(self.rows[:-1], self.scenarios)

    def test_integrated_transcript(self):
        lines = (
            (summary.DATA / "integrated.txt").read_text(encoding="ascii").splitlines()
        )
        records = [s.split(" | ") for s in lines if " | " in s]
        self.assertEqual(
            [
                (t[0], int(t[1]), int(t[2]))
                for fields, _ in records
                for t in (fields.split(),)
            ],
            list(check.schedule()),
        )
        for fields, events in records:
            case, index, _mode, *stats = fields.split()
            self.assertEqual(stats[0], stats[-1])
            self.assertEqual(stats[11], "0")
            if case.startswith("drop_"):
                self.assertEqual(int(stats[5]), 1 + int(index))
                self.assertEqual(stats[7:9], ["1", "1"])
                self.assertNotIn("NDRAIN2 3", events)
            if case.startswith("reject"):
                self.assertEqual(int(stats[5]), int(index))
                self.assertEqual(stats[7:9], ["1", "1"])
                self.assertNotIn("NDRAIN2 3", events)

    def test_wire_replays_without_relaxing_the_fleet_reader(self):
        samples = [
            json.loads(line)
            for line in (summary.DATA / "integrated.jsonl")
            .read_text(encoding="ascii")
            .splitlines()
        ]
        expected = [case for case, _, _ in check.schedule()] + ["continuous", "lapse"]
        self.assertEqual([s["case"] for s in samples], expected)
        for i, sample in enumerate(samples, 1):
            self.assertEqual(sample["generation"], f"{i:032x}")
            events, tiles = check.replay(sample)
            if sample["case"] in {"continuous", "lapse"}:
                self.assertEqual(3 in events, sample["case"] == "lapse")
                self.assertEqual(tiles[4], 256)
            if sample["case"].startswith(("reject", "drop_")):
                self.assertNotIn(3, events)
            if sample["case"] == "slow_verify":
                seen, _, _, done, ack = events[3]
                _, returned, released, _, _, verified_start, verified_end = sample[
                    "calls"
                ][0]
                self.assertLessEqual(returned, done)
                self.assertLessEqual(done, released)
                self.assertLessEqual(released, seen)
                self.assertEqual(tiles[3], 61440)
                self.assertLessEqual(verified_end, ack)
                if i == 2:
                    self.assertLessEqual(seen, sample["control"][3])
                    self.assertLessEqual(sample["control"][3], sample["control"][4])
                    self.assertLessEqual(sample["control"][4], verified_start)
                else:
                    self.assertLessEqual(verified_end, seen)
        bad = samples[1]
        bad["generation"] = "f" * 32
        with self.assertRaises(ValueError):
            check.replay(bad)

    def test_renewal_markers(self):
        lines = (
            (summary.DATA / "integrated.txt").read_text(encoding="ascii").splitlines()
        )
        self.assertEqual(
            lines[-2:],
            [
                "continuous resume3 0 attempts 2 accepted 2 next 2 uncertain 0",
                "lapse resume3 1 attempts 2 accepted 2 next 2 uncertain 0",
            ],
        )
