"""Offline PROOFTRIM1. Verify command order, real FFI intervals and worker outcomes."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from experiments.gb202.proofwork_cpu import check
from fleet_drain import _record_bytes

DATA = ROOT / "docs/gb202-proof-trim-20261218"


def records(name):
    return [
        json.loads(line)
        for line in (DATA / name).read_text(encoding="ascii").splitlines()
    ]


def read(record):
    commands = {seq: (a, b, d) for seq, a, b, d in record["commands"] if seq > 1}
    wire = ("\n".join(record["events"]) + "\n").encode("ascii")
    events, counts = _record_bytes(wire, commands, generation=record["generation"])
    return commands, events, counts


class ProofTrimTest(unittest.TestCase):
    def test_comparisons(self):
        results = {}
        for record in records("measurements.jsonl"):
            stage, mode = record["stage"], record["mode"]
            if stage == "ordered":
                continue
            commands, events, tiles = read(record)
            self.assertEqual(
                record["proof_sha256"],
                "d53298f15bce3c1a0a3153fd358b5c288b1557197755b029ab0a1e527b826fb4",
            )
            warm = mode == "warm"
            done, lease, arrived, opened, start, end, validated, r3, r4, drop = record[
                "times"
            ]
            ticks, waiting, entries, drops, verdict, work, commits, state, early = (
                record["counts"]
            )
            self.assertEqual(
                (entries, drops, verdict, work, commits, state),
                (1, int(not warm), 0, 128, 1, 0 if warm else 600),
            )
            self.assertGreater(ticks, 0)
            self.assertEqual(waiting > 0, stage == "before" and mode == "split")
            self.assertTrue(
                done
                <= lease
                <= arrived
                <= commands[3][0]
                <= commands[3][1]
                <= r3
                <= events[3][0]
                <= opened
                <= validated
            )
            self.assertTrue(arrived <= start < end <= validated <= events[3][-1])
            self.assertEqual(events[2], [done, events[3][1], 0])
            holds = [3] if warm else [3, 4, 5] if mode == "renew" else [3, 4]
            self.assertEqual(list(events), [2, *holds])
            self.assertEqual(tiles, {1: 0, **dict.fromkeys(holds, 128)})
            self.assertNotIn((stage, mode), results)
            if warm:
                self.assertEqual((drop, r4, early), (0, 0, 0))
                results[stage, mode] = None
                continue
            written = commands[4][1]
            self.assertTrue(written <= r4 <= drop <= events[4][-1])
            self.assertLessEqual(events[3][-1], events[4][0])
            if "split" in mode:
                self.assertLessEqual(r3, commands[4][0])
            else:
                self.assertEqual(r3, r4)
            if stage == "before":
                self.assertFalse(early)
                self.assertLessEqual(events[3][-1], drop)
            else:
                self.assertEqual(early, drop)
                self.assertLessEqual(drop, opened)
            if mode.startswith("natural"):
                self.assertTrue(start <= commands[3][0] <= drop <= opened <= end)
            else:
                self.assertGreaterEqual(ticks, 32)
                self.assertLessEqual(opened, start)
            results[stage, mode] = (drop - written, events[4][-1] - written)
        self.assertEqual(len(results), 14)
        self.assertEqual(results["before", "together"], (28833236, 28843336))
        self.assertEqual(results["before", "split"], (31028639, 31037939))
        self.assertEqual(results["bounded", "together"][0], 79700)
        self.assertEqual(results["bounded", "split"][0], 56700)
        self.assertEqual(results["bounded", "natural_together"], (77600, 13238216))
        self.assertEqual(results["bounded", "natural_split"], (59700, 16016320))

    def test_ordinary_controller(self):
        observed = {}
        for record in records("measurements.jsonl"):
            if record["stage"] != "ordered":
                continue
            commands, events, tiles = read(record)
            version = record["mode"]
            begin, end, drop, request_done, second, verified, commits = record["cycle"]
            self.assertEqual(commits, 2)
            self.assertEqual(list(events), list(range(2, 8)))
            self.assertEqual(
                tiles, {} if version == "1" else {1: 0, 3: 128, 4: 128, 5: 128, 6: 128}
            )
            self.assertTrue(
                begin
                <= commands[3][0]
                <= commands[5][1]
                <= drop
                <= end
                <= events[3][-1]
            )
            self.assertTrue(
                events[5][-1] <= request_done <= events[6][-1] < commands[7][0]
            )
            self.assertGreaterEqual(commands[7][0] - request_done, 350_000_000)
            self.assertTrue(
                commands[7][0] <= events[7][1] <= events[7][0] <= second <= verified
            )
            self.assertEqual(events[7][-1], events[2][0])
            observed[version] = drop - commands[5][1]
        self.assertEqual(observed, {"1": 231101, "2": 54600})

    def test_real_engine(self):
        for name in ("offline.jsonl", "pipe.jsonl"):
            rows = records(name)
            self.assertEqual(tuple(r["case"] for r in rows), check.TRIM_CASES)
            for record in rows:
                check.verify_trim(record)

    def test_reject_early_ack_or_changed_release(self):
        for field in (
            "order",
            "ack",
            "tiles",
            "admission",
            "early_release",
            "missing_proof",
        ):
            r = records("offline.jsonl")[0]
            if field == "order":
                r["events"][-2:] = reversed(r["events"][-2:])
            elif field == "early_release":
                r["control"][2] = r["trim_read"] - 1
            elif field == "missing_proof":
                r["accepted"] = 0
            else:
                frame = r["events"][2].split()
                key, value = {
                    "ack": (6, r["calls"][0][-1] - 1),
                    "tiles": (7, 129),
                    "admission": (3, 0),
                }[field]
                frame[key] = str(value)
                r["events"][2] = " ".join(frame)
            with (
                self.subTest(field=field),
                self.assertRaises((ValueError, AssertionError)),
            ):
                check.verify_trim(r)
