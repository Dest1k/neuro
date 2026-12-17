"""Static local receipt fixtures only. No GPU or reference process."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_pipe_proofs as proof
from fleet_proof_fixture import fake_proof


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reference = self.root / "fixture"
        self.reference.write_bytes(b"fixture")
        self.enterContext(patch.object(proof.panel, "CHECKER_SHA256", hashlib.sha256(b"fixture").hexdigest()))
        self.check = self.enterContext(patch.object(proof.verify, "_verify", return_value=True))
        self.output = self.root / "output"
        self.output.write_bytes(b"NRESUME1 2 199 180 0\nNDRAIN1 3 310 242 248 290 312\n"
                                b"NRESUME1 4 650 620 290\n1 2 122880 2 2 2 0 0 0\n")
        self.data = dict(target=214, cycles=1, failures=[], peer_error=None,
                         counters=[1, 2, 122880, 2, 2, 2, 0, 0, 0],
                         frames={2: [100, 102, 1000], 3: [265, 270, 0], 4: [600, 610, 1000]},
                         requests=[[260, 3, 470]], receipts=[[313, "proof-1.b64"], [660, "proof-2.b64"]])
        for i in (1, 2):
            (self.root / f"proof-{i}.b64").write_bytes(fake_proof(i, 1536, 5120))

    def replay(self):
        (self.root / "commands.json").write_text(json.dumps(self.data))
        return proof.replay(self.root, self.reference)

    def test_control_failure_does_not_invalidate_independent_proof(self):
        result = self.replay()
        self.assertTrue(result["proof_ok"] and result["drain_ok"])
        self.assertEqual(self.check.call_count, 2)
        self.assertFalse(result["pool_acceptance_checked"])
        self.output.write_bytes(self.output.read_bytes().replace(b"NDRAIN1", b"missing"))
        result = self.replay()
        self.assertTrue(result["proof_ok"])
        self.assertFalse(result["drain_ok"])

    def test_overlapping_windows_cannot_inflate_union(self):
        self.replay()
        seen = set()
        for prior in (0, 2):
            result = proof.replay(self.root, self.reference, seen=seen)
            self.assertTrue(result["proof_ok"] and result["drain_ok"])
            self.assertEqual(result["duplicates_with_earlier"], prior)
            self.assertEqual(len(seen), 2)

    def test_rejection_and_duplicates_cannot_pass(self):
        self.check.return_value = False
        result = self.replay()
        self.assertTrue(result["drain_ok"])
        self.assertFalse(result["proof_ok"])
        self.check.return_value = True
        (self.root / "proof-2.b64").write_bytes((self.root / "proof-1.b64").read_bytes())
        result = self.replay()
        self.assertEqual(result["unique_roots"], 1)
        self.assertFalse(result["proof_ok"])

    def test_manifest_and_counter_mismatch(self):
        for key, value in (("peer_error", "io"), ("target", 210), ("receipts", []),
                           ("receipts", [[1, "../proof-1.b64"], [2, "proof-2.b64"]])):
            with self.subTest(key=key), patch.dict(self.data, {key: value}), self.assertRaises(ValueError):
                self.replay()
        self.output.write_bytes(self.output.read_bytes().replace(b"122880", b"61440"))
        with self.assertRaises(ValueError):
            self.replay()
        self.check.assert_not_called()

    def test_no_capture_outside_bound(self):
        for device, count in ((-1, 1), (32, 1), (0, 65), (0, 0), (False, 1)):
            with self.assertRaises(ValueError):
                proof.capture(self.reference, device, count, self.root / "never")
        self.assertFalse((self.root / "never").exists())


if __name__ == "__main__":
    unittest.main()
