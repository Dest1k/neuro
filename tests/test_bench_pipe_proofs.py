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
        self.assertEqual(result["hit_timing"]["summary"]["all"]["matched"], 1)
        self.assertEqual(result["hit_timing"]["summary"]["all"]["uncovered_ns"], 1)
        self.assertEqual(result["hit_timing"]["summary"]["ack_entry_gt_5ms"]["requests"], 0)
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

    def test_slow_ack_replay_preserves_integer_nanoseconds(self):
        self.data["attempt_timing"] = True
        entry = 1 << 54
        end = entry + 6_000_000
        self.data["frames"] = {2: [100, 102, 1000], 3: [entry, entry, 0],
                               4: [end, end + 1, 1000]}
        self.data["requests"] = [[entry, 3, end]]
        for delta, slow in ((5_000_000, 0), (5_000_001, 1)):
            with self.subTest(delta=delta):
                # The hold was seen exactly at entry. The ACK came later.
                self.output.write_bytes(self.WARMUP + (
                    f"NHIT1 {entry-5} {entry-4} {entry-3} {entry-2} {entry-1} {entry} {entry+1}\n"
                    f"NRESUME1 2 199 180 0\n"
                    f"NDRAIN1 3 {entry} {entry-7} {entry-6} {entry-5} {entry+delta}\n"
                    f"NRESUME1 4 {end+3} {end+2} {entry-5}\n"
                    "1 2 122880 2 2 2 0 0 0\n").encode("ascii"))
                report = self.replay()
                self.assertTrue(report["proof_ok"] and report["drain_ok"] and report["timing_ok"])
                summary = report["hit_timing"]["summary"]
                self.assertEqual(summary["ack_entry_gt_5ms"]["matched"], slow)
                self.assertEqual(summary["all"]["done_before_entry"], 1)
                self.assertEqual(summary["all"]["window_ns"], 0)
                self.assertEqual(summary["all"]["uncovered_ns"], 0)
                self.assertEqual(sum(summary["all"]["overlap_ns"].values()), 0)

        # A floating-point entry would silently round the one-nanosecond excess away.
        self.data["requests"][0][0] = float(entry)
        report = self.replay()
        self.assertTrue(report["proof_ok"] and report["drain_ok"])
        self.assertFalse(report["timing_ok"])
        self.assertNotIn("hit_timing", report)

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
        self.assertNotIn("timing_ok", result)
        self.assertNotIn("hit_timing", result)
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


class HitTimingSummaryTests(unittest.TestCase):
    """Synthetic nanosecond logs only. No worker, GPU, peer or reference process."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "output"

    def timing(self, rows, hits):
        """One NDRAIN1 row per request, intervening resumes and ordered NHIT1 rows.

        rows: sequence, entry, seen, admitted, submit, done, drain ACK.
        hits: seven-value NHIT1 lists, strictly increasing by done.
        """
        lines = []
        frames = {}
        requests = []
        prior_done = None
        for seq, entry, seen, admitted, submit, done, ack in rows:
            if prior_done is not None:
                # The next hit belongs to work resumed between two holds.
                # Preserve the measured work times and the timing oracle.
                grant = requests[-1][2]
                self.assertLessEqual(grant, admitted)
                self.assertEqual(seq, requests[-1][1] + 2)
                frames[seq - 1] = [grant, grant, 1000]
                lines.append(f"NRESUME1 {seq - 1} {done} {admitted} {prior_done}\n")
            lines.append(f"NDRAIN1 {seq} {seen} {admitted} {submit} {done} {ack}\n")
            frames[seq] = [entry, entry, 0]
            prior_done = done
            # The controller's end is later than the worker's drain ACK; only the
            # latter selects the slow group.
            requests.append([entry, seq, ack + 123])
        for times in hits:
            lines.append("NHIT1 " + " ".join(map(str, times)) + "\n")
        self.log.write_bytes("".join(lines).encode("ascii"))
        data = dict(frames=frames, requests=requests,
                    counters=[1, len(rows), 61440 * len(rows), len(hits), len(hits), len(hits),
                              0, 0, 0])
        return proof._hit_timing(self.log, data)

    def test_strict_five_ms_boundary_and_grouped_counts(self):
        timing = self.timing([
            (2, 10_000_000, 10_000_300, 10_000_050, 10_000_060, 10_000_100, 15_000_000),
            (4, 16_000_000, 16_000_600, 15_999_800, 15_999_850, 15_999_900, 21_000_001),
            (6, 22_000_000, 22_000_400, 21_999_700, 21_999_750, 21_999_800, 28_000_000),
        ], [
            [10_000_100, 10_000_120, 10_000_150, 10_000_180, 10_001_000, 10_001_050, 10_001_200],
            [15_999_900, 15_999_920, 15_999_950, 15_999_980, 16_000_100, 16_000_150, 16_000_500],
        ])
        summary = timing["summary"]
        self.assertEqual(summary["threshold_ns"], 5_000_000)
        self.assertEqual(summary["all"], dict(
            requests=3, matched=2, unmatched=1, done_before_entry=2, window_ns=800,
            overlap_ns=dict(to_proof=20, proof=30, verify=30, to_ledger=220, ledger=50,
                            finish=350), uncovered_ns=100))
        slow_overlap = dict(to_proof=0, proof=0, verify=0, to_ledger=100, ledger=50, finish=350)
        self.assertEqual(summary["ack_entry_gt_5ms"], dict(
            requests=2, matched=1, unmatched=1, done_before_entry=2, window_ns=600,
            overlap_ns=slow_overlap, uncovered_ns=100))
        # Drain ACK is exactly 5 ms / 5 ms + 1 ns; the controller end is 123 ns later.
        self.assertEqual([match["sequence"] for match in timing["matches"]], [2, 4])
        self.assertEqual(timing["hits"], 2)

    def test_no_exact_match_leaves_coverage_empty(self):
        timing = self.timing([
            (2, 1_000_000, 1_000_150, 999_900, 999_920, 999_950, 1_000_160),
        ], [[1_000_100, 1_000_110, 1_000_120, 1_000_130, 1_000_140, 1_000_150, 1_000_160]])
        self.assertEqual(timing["matches"], [])
        self.assertEqual(timing["summary"]["all"], dict(
            requests=1, matched=0, unmatched=1, done_before_entry=1, window_ns=0,
            overlap_ns=dict(to_proof=0, proof=0, verify=0, to_ledger=0, ledger=0, finish=0),
            uncovered_ns=0))
        self.assertEqual(timing["summary"]["ack_entry_gt_5ms"]["requests"], 0)

    def test_incomplete_coverage_and_empty_window(self):
        timing = self.timing([
            (2, 1_000_000, 1_000_200, 1_000_010, 1_000_020, 1_000_030, 1_000_250),
            (4, 1_001_000, 1_001_000, 1_000_900, 1_000_910, 1_000_920, 1_001_050),
        ], [
            [1_000_030, 1_000_040, 1_000_050, 1_000_060, 1_000_070, 1_000_080, 1_000_090],
            [1_000_920, 1_000_930, 1_000_940, 1_000_950, 1_000_960, 1_000_970, 1_000_980],
        ])
        # First window ends after the last stage. The second starts and ends at entry.
        self.assertEqual([match["window_ns"] for match in timing["matches"]], [170, 0])
        self.assertEqual(timing["summary"]["all"], dict(
            requests=2, matched=2, unmatched=0, done_before_entry=1, window_ns=170,
            overlap_ns=dict(to_proof=10, proof=10, verify=10, to_ledger=10, ledger=10,
                            finish=10), uncovered_ns=110))

    def test_seen_before_finish_clips_every_stage(self):
        timing = self.timing([
            (2, 1_000_000, 1_000_065, 1_000_000, 1_000_010, 1_000_020, 1_000_070),
        ], [[1_000_020, 1_000_030, 1_000_040, 1_000_050, 1_000_060, 1_000_070, 1_000_500]])
        match, = timing["matches"]
        self.assertEqual((match["window_ns"], match["stage_ns"]["finish"]), (45, 430))
        self.assertEqual(timing["summary"]["all"]["overlap_ns"], dict(
            to_proof=10, proof=10, verify=10, to_ledger=10, ledger=5, finish=0))
        self.assertEqual(timing["summary"]["all"]["uncovered_ns"], 0)

    def test_done_before_entry_starts_window_at_entry(self):
        timing = self.timing([
            (2, 1_000_100, 1_000_150, 1_000_000, 1_000_010, 1_000_020, 1_000_160),
        ], [[1_000_020, 1_000_030, 1_000_040, 1_000_050, 1_000_100, 1_000_130, 1_000_200]])
        match, = timing["matches"]
        self.assertEqual((match["window_start_ns"], match["window_ns"]), (1_000_100, 50))
        self.assertEqual(timing["summary"]["all"]["done_before_entry"], 1)
        self.assertEqual(timing["summary"]["all"]["overlap_ns"], dict(
            to_proof=0, proof=0, verify=0, to_ledger=0, ledger=30, finish=20))
        self.assertEqual(timing["summary"]["all"]["uncovered_ns"], 0)


if __name__ == "__main__":
    unittest.main()
