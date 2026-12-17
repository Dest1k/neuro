"""Synthetic captures with a fake subprocess. No proof validity claims."""
import base64
import gzip
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_fleet_window as fleet


def proof(n):
    header = struct.pack("<5Q", 1024, 2048, 4096, 128, 32)
    raw = header + bytes(32 * 1032 + 8 + 32 * 8 + 8) + bytes([n]) * 32
    return base64.b64encode(gzip.compress(raw, mtime=0))


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workers = {}
        for d, stamps, samples in (
                (0, [90, 100, 150, 180, 210], [(50, 0), (100, 1), (150, 2), (180, 2), (210, 2)]),
                (1, [170], [(100, 0), (130, 0), (150, 0), (200, 1), (210, 1)])):
            folder = self.root / str(d)
            folder.mkdir()
            events = []
            for i, t in enumerate(stamps, 1):
                name = f"proof-{i}.b64"
                events.append((t, name))
                (folder / name).write_bytes(proof(d * 10 + i))
            (folder / "output").write_text("".join(f"NPROG1 {t} {tiles} 500\n" for t, tiles in samples))
            counters = [1, 10, 10 * 8 * 2048] + [len(events)] * 3 + [0] * 3
            workers[str(d)] = dict(exit=0, error=None, receipts=events, counters=counters)
        batch = [dict(first_ns=100, last_ns=180, ok=True), dict(first_ns=130, last_ns=210, ok=True)]
        result = dict(finished=True, pool_acceptance_checked=False, workers=workers, devices=[0, 1],
                      cols=2048, calls=[dict(index=6, controlled=True, batch=batch)])
        (self.root / "result.json").write_text(json.dumps(result))
        self.seen = []
        self.runner = self.enterContext(patch.object(fleet.subprocess, "run", side_effect=self.reference))

    def reference(self, cmd, cwd, **_):
        args = dict(zip(cmd[1::2], cmd[2::2]))
        self.assertEqual(args["--header-hex"], bytes((11 + 7 * i) % 256 for i in range(76)).hex())
        self.assertEqual(args["--cert-version"], "3")
        self.assertEqual(args["--nbits"], "0x1b400000")
        raw = base64.b64decode((cwd / args["--proof-base64-file"]).read_bytes(), validate=True)
        self.assertEqual(struct.unpack_from("<5Q", raw), (1024, 2048, 4096, 128, 32))
        self.seen.append(raw[-1])
        answer = dict(verified=True, verifier="official_pearl_verify_plain_proof", stage="verified",
                      upstream_commit=fleet.REFERENCE, cert_version=3, nbits=fleet.NBITS, proof_bytes=len(raw))
        if raw[-1] == 99:
            answer["nbits"] = "0x1e080000"
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer).encode())

    def test_all_proofs_and_batch_intersections(self):
        result = fleet.verify_window(self.root, __file__)
        self.assertTrue(result["ok"])
        self.assertEqual(self.seen, [1, 2, 3, 4, 5, 11])
        self.assertEqual(result["verified"], 6)
        self.assertEqual(result["per_device"]["0"]["verified"], 5)
        first, second = result["calls"][0]["batch"]
        self.assertEqual((first["verified"], second["verified"]), (4, 4))
        self.assertEqual((first["with_progress"], second["with_progress"]), (2, 1))
        self.assertEqual(first["per_device"]["1"]["with_progress"], 0)
        self.assertEqual(second["per_device"]["1"]["with_progress"], 1)

    def test_duplicate_and_wrong_target_fail_without_skipping_remaining_files(self):
        (self.root / "0/proof-2.b64").write_bytes(proof(99))
        (self.root / "1/proof-1.b64").write_bytes(proof(1))
        result = fleet.verify_window(self.root, __file__)
        self.assertEqual(len(self.seen), 6)
        self.assertFalse(result["ok"])
        self.assertEqual(result["duplicate_roots"], 1)
        self.assertEqual(result["verified"], 5)

    def test_missing_progress_is_unknown_and_orphans_rejected(self):
        (self.root / "1/output").unlink()
        result = fleet.verify_window(self.root, __file__)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["calls"][0]["batch"][0]["with_progress"])
        (self.root / "0/proof-6.b64").write_bytes(proof(6))
        with self.assertRaises(ValueError):
            fleet.verify_window(self.root, __file__)


if __name__ == "__main__":
    unittest.main()
