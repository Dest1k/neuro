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
    WARMUP = b"NHIT1 199 201 201 204 205 208 209\n"
    HIT = b"NHIT1 290 291 295 296 300 308 309\n"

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

    def test_exact_done_with_warmup_and_clipped_intervals(self):
        self.data["attempt_timing"] = True
        log = self.output.read_bytes()
        self.output.write_bytes(self.WARMUP + self.HIT + log)
        result = self.replay()
        self.assertTrue(result["proof_ok"] and result["drain_ok"] and result["timing_ok"])
        self.assertEqual(result["hit_timing"]["hits"], 2)
        match, = result["hit_timing"]["matches"]
        self.assertEqual((match["sequence"], match["done_ns"], match["hold_seen_ns"]), (3, 290, 310))
        self.assertEqual((match["window_start_ns"], match["window_ns"]), (290, 20))
        self.assertEqual(match["stage_ns"], dict(to_proof=1, proof=4, verify=1, to_ledger=4, ledger=8, finish=1))
        self.data["requests"][0][0] = 294
        self.data["frames"][3] = [295, 300, 0]
        match, = self.replay()["hit_timing"]["matches"]
        self.assertEqual((match["window_start_ns"], match["window_ns"]), (294, 16))
        self.assertEqual(match["overlap_ns"], dict(match["stage_ns"], to_proof=0, proof=1))
        # A queue wait may service the hold before the attempt finishes.
        self.output.write_bytes(self.WARMUP + self.HIT.replace(b"309", b"340") + log)
        match, = self.replay()["hit_timing"]["matches"]
        self.assertEqual((match["stage_ns"]["finish"], match["overlap_ns"]["finish"]), (32, 2))
        # A near miss with identical receipts cannot stand in for the exact callback.
        self.output.write_bytes(self.WARMUP + self.HIT.replace(b"290", b"289") + log)
        self.assertEqual(self.replay()["hit_timing"]["matches"], [])

    def test_missing_or_corrupt_timing_preserves_proof_and_drain(self):
        self.data["attempt_timing"] = True
        log = self.output.read_bytes()
        both = self.WARMUP + self.HIT
        for rows in (b"", self.HIT, both + b"NHIT1 OVERFLOW\n", both + self.HIT,
                     self.HIT * 2, self.HIT + self.WARMUP, both.replace(b"295", b"no"),
                     both.replace(b"308", b"299"), both.replace(b" 309", b""), both.replace(b"209", b"300"),
                     both.replace(b"309", str(2**63).encode())):
            with self.subTest(rows=rows):
                self.output.write_bytes(rows + log)
                result = self.replay()
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["timing_ok"])
                self.assertNotIn("hit_timing", result)

    def test_cli_enforces_only_requested_diagnostics(self):
        args = ["bench", "--root", str(self.root), "--reference", str(self.reference)]
        for flag, status in ((None, 0), (False, 0), (True, 1), (1, 1)):
            if flag is not None:
                self.data["attempt_timing"] = flag
            (self.root / "commands.json").write_text(json.dumps(self.data))
            with self.subTest(flag=flag), patch.object(sys, "argv", args), patch("builtins.print") as out:
                self.assertEqual(proof.main(), status)
                self.assertEqual(json.loads(out.call_args.args[0])["passed"], status == 0)

    def test_capture_records_and_forwards_opt_in_without_launch(self):
        for flag in (False, True):
            root = self.root / str(flag)
            with (patch.object(proof, "Peer") as peer, patch("subprocess.Popen", side_effect=OSError) as launch,
                  self.assertRaises(OSError)):
                peer.return_value.__enter__.return_value.receipts = []
                proof.capture(self.reference, 0, 1, root, attempt_timing=flag)
            self.assertEqual(launch.call_args.args[0].count("--attempt-timing"), int(flag))
            self.assertIs(json.loads((root / "commands.json").read_bytes())["attempt_timing"], flag)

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
