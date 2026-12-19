"""Reproduce compact B comparisons with the original BCEXIT7 accounting. No worker calls."""

import json
import runpy
import sys
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
bp = SimpleNamespace(**runpy.run_path(str(HERE / "bpair46.py")))
bc = SimpleNamespace(**runpy.run_path(str(HERE.parent / "bcexit7/check_rates.py")))


CASES = {
    "width": (HERE, "stock", "b1"),
    "reserve": (HERE, "b1", "b1-one"),
    "reset": (HERE.parent / "batchreset65", "early", "late"),
    "panel": (HERE.parent / "batchdirect66", "batch", "direct"),
}


class CompactPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.source = bc.build()
        cls.profile = bc.verified(bc.PROFILE.read_bytes(), bc.AUX)

    def reader(self):
        with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
            sys.modules["attempt_profile"] = bc.load(
                "attempt_profile", bc.PROFILE, self.profile
            )
            return bc.load("width_reader", bc.SOURCE, self.source)

    def fixture(self, index, order, variant, pair="width"):
        spec = bp.slot("bc55-" + str(index) * 24, order, variant, pair=pair)
        row = bc.sample("B", spec["sha256"])
        # Distinguish both orders and both time intervals in the raw reports.
        if variant == CASES[pair][2]:
            wall, steady = {1: (96, 40), 2: (160, 88)}[index]
            full = row["samples"][0]
            for part, count, seconds in (
                (full, wall, full["job_seconds"]),
                (full["steady"], steady, full["steady"]["seconds"]),
            ):
                part.update(
                    attempts=count,
                    checked_tiles=count * 61440,
                    th_s=count * 32212254720 / 1e12 / seconds,
                )
            full.update(
                attempts_s=wall / full["job_seconds"], configured_th_s=full["th_s"]
            )
            row["median_wall_th_s"]["5120"] = full["th_s"]
        path = spec["workspace"] + "/neuro-rate-12345678/job.ledger.compact1536"
        ledger = {
            "path": path,
            "sha256": sha256(path.encode()).hexdigest(),
            "bytes": 80,
        }
        row["samples"][0].update(ledger=ledger, job_sha256=bp.JOB_HASH)
        return spec, row, deepcopy(ledger)

    def records(self, pair):
        directory, control, experiment = CASES[pair]
        manifest = (directory / "SHA256SUMS").read_bytes()
        records = []
        for index, order in enumerate(
            ((control, experiment), (experiment, control)), 1
        ):
            selected = bp.plan(pair, reverse=index == 2)
            self.assertEqual(selected["order"], list(order))
            self.assertEqual(set(selected["workers"]), set(order))
            self.assertEqual(sha256(manifest).hexdigest(), selected["manifest"])
            record = {"order": list(order)}
            if pair != "width":
                record["comparison"] = selected
            for variant in order:
                spec, row, ledger = self.fixture(index, order, variant, pair)
                self.assertEqual(selected["workers"][variant], spec["sha256"])
                self.assertIn(
                    f"{spec['sha256']}  {variant}/neuro_miner",
                    manifest.decode().splitlines(),
                )
                record["issue"] = spec["issue"]
                reader = self.reader()
                record[variant] = bp.read_stage(
                    spec, json.dumps(row), ledger, reader, pair=pair
                )
                with self.assertRaises(ValueError):
                    bp.read_stage(spec, json.dumps(row), ledger, reader, pair=pair)
            records.append(record)
        return records

    def test_orders(self):
        for pair, (_, control, _) in CASES.items():
            with self.subTest(pair=pair):
                records = self.records(pair)
                forward, reverse = bp.compare(*records, pair=pair)
                self.assertAlmostEqual(forward["wall"], 0.75)
                self.assertAlmostEqual(forward["steady"], 0.625)
                self.assertAlmostEqual(reverse["wall"], 1.25)
                self.assertAlmostEqual(reverse["steady"], 1.375)
                if pair == "width":
                    self.assertEqual(bp.compare(*records), [forward, reverse])
                with self.assertRaises(ValueError):
                    bp.compare(*reversed(records), pair=pair)
                for key in ("ledger", "binding"):
                    wrong = deepcopy(records)
                    wrong[1][control][key] = wrong[0][control][key]
                    with self.assertRaises(ValueError):
                        bp.compare(*wrong, pair=pair)

    def test_plan_slots(self):
        for pair in CASES:
            for reverse in (False, True):
                selected = bp.plan(pair, reverse=reverse)
                order = selected["order"]
                for pos, name in enumerate(order, 1):
                    binding = bp.slot("bc55-" + "f" * 24, order, name, pair=pair)
                    self.assertEqual(binding["ordinal"], str(pos))
                    self.assertEqual(binding["sha256"], selected["workers"][name])
                    self.assertEqual(binding["order"], order)

    def test_explicit_comparison(self):
        records = self.records("width")
        # Old width records omit the plan. A present plan must always match,
        # even when reserve shares the same manifest and one worker.
        expected = bp.compare(*records)
        for reverse, record in zip((False, True), records):
            record["comparison"] = bp.plan("width", reverse=reverse)
        self.assertEqual(bp.compare(*records), expected)
        for bad in (bp.plan("reserve"), bp.plan("width", reverse=True), None):
            records[0]["comparison"] = bad
            with self.assertRaisesRegex(ValueError, "plan mismatch"):
                bp.compare(*records)
        for pair in ("reserve", "reset", "panel"):
            records = self.records(pair)
            del records[1]["comparison"]
            with self.assertRaisesRegex(ValueError, "plan mismatch"):
                bp.compare(*records, pair=pair)

    def test_foreign_pair(self):
        for pair, (_, control, experiment) in CASES.items():
            records = self.records(pair)
            for other, (_, a, b) in CASES.items():
                if pair == other:
                    continue
                with self.subTest(pair=pair, other=other):
                    with self.assertRaises(ValueError):
                        bp.compare(*records, pair=other)
                    spec, row, receipt = self.fixture(
                        1, (control, experiment), experiment, pair
                    )
                    # Use a valid foreign binary, leaving the intended ledger intact.
                    row["executable_sha256"] = bp.plan(other)["workers"][
                        a if b == experiment else b
                    ]
                    with self.assertRaises(ValueError):
                        bp.read_stage(
                            spec, json.dumps(row), receipt, self.reader(), pair=pair
                        )
                    # Even a complete, internally consistent foreign slot must be rejected.
                    slot, raw, receipt = self.fixture(1, (a, b), a, other)
                    with self.assertRaises(ValueError):
                        bp.read_stage(
                            slot, json.dumps(raw), receipt, self.reader(), pair=pair
                        )

    def test_shared_b1(self):
        # Same issue, binary, ordinal and job. The width ledger is not a reserve ledger.
        width, _, ledger = self.fixture(2, ("b1", "stock"), "b1")
        reserve, row, _ = self.fixture(2, ("b1", "b1-one"), "b1", "reserve")
        self.assertEqual(width["sha256"], reserve["sha256"])
        self.assertEqual(width["ordinal"], reserve["ordinal"])
        row["samples"][0]["ledger"] = ledger
        with self.assertRaises(ValueError):
            bp.read_stage(
                reserve, json.dumps(row), ledger, self.reader(), pair="reserve"
            )

    def test_plan_identity(self):
        with self.assertRaises(ValueError):
            bp.plan("arbitrary")
        with self.assertRaises(ValueError):
            bp.plan("reset", reverse="false")
        records = self.records("panel")
        records[0]["comparison"]["manifest"] = bp.plan("reset")["manifest"]
        with self.assertRaises(ValueError):
            bp.compare(*records, pair="panel")

    def test_refusals(self):
        order = ("stock", "b1")
        for change in (
            lambda s, r, l: s.update(ordinal="2"),
            lambda s, r, l: r.update(executable_sha256=bp.WORKERS["b1"]),
            lambda s, r, l: r["samples"][0].update(job_sha256="0" * 64),
            lambda s, r, l: r.update(controlled=True),
            lambda s, r, l: r["samples"][0].update(timing={}),
            lambda s, r, l: r["samples"][0].update(checked_tiles=1),
            lambda s, r, l: l.update(sha256="0" * 64),
            lambda s, r, l: l.update(path="../job.ledger.compact1536"),
        ):
            spec, row, receipt = self.fixture(1, order, "stock")
            change(spec, row, receipt)
            with self.assertRaises(ValueError):
                bp.read_stage(spec, json.dumps(row), receipt, self.reader())
        with self.assertRaises(ValueError):
            bp.slot("bc55-" + "0" * 24, ("stock", "b1-one"), "stock")
        with self.assertRaises(ValueError):
            bp.driver(b"unverified bench")


if __name__ == "__main__":
    unittest.main()
