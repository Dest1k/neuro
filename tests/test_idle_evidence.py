"""Synthetic coordinator states. No service access or external fixtures."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from idle_evidence import checked_evidence, idle_evidence


FIELDS = ("queued", "active", "unknown")
PHASES = (("site", None), ("initial", None), ("final", (4, 3)))


class IdleEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.base = dict(miner_generation=4, runtime_generation=3)
        self.clean = dict(self.base, queued=[], active=[], unknown=[])

    def test_all_shapes(self):
        absent = object()
        private = "synthetic-entry-never-emit"
        states = (
            ([], "empty"),
            ([private], "present"),
            ({}, "invalid"),
            (None, "invalid"),
            (private, "invalid"),
            (absent, "missing"),
        )
        for comb in product(states, repeat=3):
            values = dict(zip(FIELDS, comb))
            snapshot = dict(self.base)
            snapshot.update({k: v for k, (v, _) in values.items() if v is not absent})
            before = deepcopy(snapshot)
            for phase, ref in PHASES:
                row = idle_evidence(snapshot, phase, ref)
                expected = dict(
                    phase=phase, snapshot="object",
                    generation="same" if ref else "sampled",
                )
                expected.update({k: v for k, (_, v) in values.items()})
                self.assertEqual(checked_evidence(row), expected)
                self.assertNotIn(private, json.dumps(row))
                self.assertEqual(snapshot, before)

    def test_unknown_does_not_imply_active(self):
        snapshot = dict(self.clean, unknown=[object(), object()])
        row = checked_evidence(idle_evidence(snapshot, "final", (4, 3)))
        self.assertEqual([row[k] for k in FIELDS], ["empty", "empty", "present"])

    def test_wrong_snapshot_type(self):
        for value in ([], None, True, 12, ""):
            row = checked_evidence(idle_evidence(value, "initial"))
            self.assertEqual(row["snapshot"], "invalid")
            self.assertEqual(row["generation"], "invalid")
            self.assertEqual([row[k] for k in FIELDS], ["missing"] * 3)

    def test_generations(self):
        row = idle_evidence(self.clean, "final", (1, 3))
        self.assertEqual(checked_evidence(row)["generation"], "changed")
        for value in (True, None, "4", 3.0, -1):
            for field in ("miner_generation", "runtime_generation"):
                snapshot = dict(self.clean, **{field: value})
                row = idle_evidence(snapshot, "final", (4, 3))
                self.assertEqual(checked_evidence(row)["generation"], "invalid")

    def test_reject_unsafe_or_inconsistent_evidence(self):
        clean = idle_evidence(self.clean, "initial")
        missing = dict(clean)
        del missing["active"]
        for malformed in (
            None, missing, dict(clean, extra="value"), dict(clean, active=["entry"]),
            dict(clean, queued="id"), dict(clean, generation="same"),
            dict(clean, phase="final"), dict(clean, snapshot="invalid"),
        ):
            with self.assertRaises(ValueError):
                checked_evidence(malformed)
        with self.assertRaises(ValueError):
            idle_evidence(self.clean, "other")


if __name__ == "__main__":
    unittest.main()
