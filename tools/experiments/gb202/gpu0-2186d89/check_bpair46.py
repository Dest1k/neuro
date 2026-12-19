"""Reproduce width binding with the original BCEXIT7 accounting. No worker calls."""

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


class WidthPair(unittest.TestCase):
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

    def fixture(self, index, order, variant):
        spec = bp.slot("bc55-" + str(index) * 24, order, variant)
        row = bc.sample("B", spec["sha256"])
        # Distinguish both orders and both time intervals in the raw reports.
        if variant == "b1":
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
            full.update(attempts_s=wall / full["job_seconds"], configured_th_s=full["th_s"])
            row["median_wall_th_s"]["5120"] = full["th_s"]
        path = spec["workspace"] + "/neuro-rate-12345678/job.ledger.compact1536"
        ledger = {
            "path": path,
            "sha256": sha256(path.encode()).hexdigest(),
            "bytes": 80,
        }
        row["samples"][0].update(ledger=ledger, job_sha256=bp.JOB_HASH)
        return spec, row, deepcopy(ledger)

    def test_orders(self):
        records = []
        manifest = (HERE / "SHA256SUMS").read_bytes()
        self.assertEqual(sha256(manifest).hexdigest(), bp.MANIFEST)
        for index, order in enumerate((("stock", "b1"), ("b1", "stock")), 1):
            record = {"order": list(order)}
            for variant in order:
                spec, row, ledger = self.fixture(index, order, variant)
                self.assertIn(
                    f"{spec['sha256']}  {variant}/neuro_miner",
                    manifest.decode().splitlines(),
                )
                record["issue"] = spec["issue"]
                reader = self.reader()
                record[variant] = bp.read_stage(spec, json.dumps(row), ledger, reader)
                with self.assertRaises(ValueError):
                    bp.read_stage(spec, json.dumps(row), ledger, reader)
            records.append(record)
        forward, reverse = bp.compare(*records)
        self.assertAlmostEqual(forward["wall"], 0.75)
        self.assertAlmostEqual(forward["steady"], 0.625)
        self.assertAlmostEqual(reverse["wall"], 1.25)
        self.assertAlmostEqual(reverse["steady"], 1.375)
        with self.assertRaises(ValueError):
            bp.compare(*reversed(records))
        for key in ("ledger", "binding"):
            wrong = deepcopy(records)
            wrong[1]["stock"][key] = wrong[0]["stock"][key]
            with self.assertRaises(ValueError):
                bp.compare(*wrong)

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
