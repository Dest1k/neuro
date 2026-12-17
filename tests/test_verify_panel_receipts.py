"""Synthetic panel envelopes and a stubbed official checker, all in memory."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_panel_receipts as panel
import capture_panel_receipts as peer


def proof(mode, anchor, marker=1):
    m, n, k, rank = panel.SHAPES[mode]
    raw = bytearray(struct.pack("<4Q", m, n, k, rank))
    for extent, rows, start, root in ((m, panel.TILES[mode][0], 0, marker),
                                      (n, panel.TILES[mode][1], anchor, 2)):
        count = rows * k // 1024
        raw += struct.pack("<Q", count)
        raw += (struct.pack("<Q", 1024) + bytes(1024)) * count
        raw += struct.pack("<Q", count)
        first = start * k // 1024
        raw += struct.pack(f"<{count}Q", *range(first, first + count))
        raw += struct.pack("<Q32sQQ", extent * k // 1024, bytes([root]) * 32, 0, rows)
        raw += struct.pack(f"<{rows}Q", *range(start, start + rows))
    return bytes(raw)


class PanelReceiptTests(unittest.TestCase):
    def setUp(self):
        self.ref = Path(__file__).resolve()
        self.enterContext(patch.object(panel, "CHECKER_SHA256", hashlib.sha256(self.ref.read_bytes()).hexdigest()))
        self.checker = self.enterContext(patch.object(panel.subprocess, "run", side_effect=self.check))

    def check(self, cmd, **kwargs):
        args = dict(zip(cmd[1::2], cmd[2::2]))
        expected = getattr(self, "headers", {}).get(self.checker.call_count, panel.HEADER)
        self.assertEqual(args["--header-hex"], expected)
        self.assertEqual(args["--cert-version"], "3")
        self.assertEqual(args["--nbits"], "0x1b040000")
        self.assertEqual(args["--proof-base64-file"], "/dev/stdin")
        raw = base64.b64decode(kwargs["input"], validate=True)
        report = dict(verified=True, verifier="official_pearl_verify_plain_proof", stage="verified",
                      cert_version=3, upstream_commit=panel.REFERENCE, nbits=panel.NBITS, proof_bytes=len(raw))
        return SimpleNamespace(returncode=0, stdout=json.dumps(report).encode())

    def replay(self, mode, proofs, alter=None, *, compact=False):
        root = Path("capture")
        files = {root / f"p{i:03d}.gz": gzip.compress(raw) for i, raw in enumerate(proofs)}
        records = [[i, hashlib.sha256(raw).hexdigest(), len(raw)] for i, raw in enumerate(proofs)]
        if alter:
            alter(records, files)
        files[root / "manifest.json"] = json.dumps([mode, 20, records]).encode()
        with (patch.object(panel, "_read", side_effect=lambda path, limit: files[path]),
              patch.object(Path, "glob", return_value=[p for p in files if p.suffix == ".gz"])):
            return panel.verify_panel(root, self.ref, compact=compact)

    def sample(self, mode, raw, *, legacy=False, **timing):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        digest = hashlib.sha256(raw).hexdigest()
        manifest = [mode, 20, [[20.0, digest, len(raw)]]]
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")
        (root / "p000.gz").write_bytes(gzip.compress(raw, 1))
        if not legacy:
            data = dict(schema="pearl-panel-v2", window_ns=20_000_000_000, receipt_ns=[19_999_999_999],
                        raw_sha256=[digest], header=panel.HEADER, cert_version=3, target=panel.TARGET)
            data.update(timing)
            (root / "receipt_ns.json").write_text(json.dumps(data), encoding="ascii")
        return root

    def tracked(self, kind, *, timed=False, pipe=False):
        controlled, compact = kind == "controlled", kind != "srb"
        mode = "n" if compact else "s"
        gpu = dict(uuid="GPU-aaaaaaaa-1111-2222-3333-0123456789ab", index=2,
                   pci_bus_id="0000:AB:00.0", driver_version="555.01")
        root = self.sample(mode, proof("compact" if compact else mode, 0), start_ns=100,
                           acknowledged_frames=2)
        batch, progress, srb_id = compact and not controlled, compact, None if compact else 1
        args = peer.command(mode, "miner", 12345, root, batch, compact, controlled=controlled,
                            progress=progress, attempt_timing=timed, srb_id=srb_id, pipe=pipe)
        meta = dict(schema="pearl-panel-trial-v1", engine=mode, batch=batch, compact=compact,
                    run_mode=kind, progress=progress, attempt_timing=timed, gpu=gpu, srb_id=srb_id,
                    executable_sha256="b" * 64, capture_sha256="a" * 64, seconds=20,
                    manifest_sha256=hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest(),
                    timing_sha256=hashlib.sha256((root / "receipt_ns.json").read_bytes()).hexdigest(),
                    argv=["bench.log" if a == str(root / "bench.log") else a for a in args[1:]])
        if pipe:
            meta.update(pipe=True, pipe_sequence=90, pipe_closed_at_exit=False)
        if progress:
            lines = [f"NPROG1 {i * 100000000} {i * 61440} {1000 if controlled else -2}"
                     for i in range(230)]
            if controlled:
                lines.insert(1, "NRESUME1 71 101000000 100100000 0")
            if timed:
                lines.append("NSTEP1 4 1 1 2 3 4 5 6 7 0 0 80 350000 3000 130 0")
            lines.append(f"1 257 {257 * 61440} 2 2 2 0 0 0")
            output = ("\n".join(lines) + "\n").encode()
            (root / "progress.log").write_bytes(output)
            meta.update(peer.progress_bytes(output, 20, compact, controlled, 2, attempt_timing=timed,
                                            pipe_sequence=meta.get("pipe_sequence")))
        (root / "trial.json").write_text(json.dumps(meta), encoding="ascii")
        return root, meta

    def test_trial_evidence_reports_no_raw_device_or_invocation(self):
        for kind, timed in (("srb", False), ("standalone", False), ("controlled", False), ("controlled", True)):
            root, meta = self.tracked(kind, timed=timed)
            result = panel.verify_panel(root, self.ref, compact=meta["compact"])
            self.assertTrue(result["passed"])
            info = result["trial"]
            self.assertEqual(info["run_mode"], kind)
            self.assertNotIn("pipe", info)
            self.assertEqual(info["trial_sha256"], hashlib.sha256((root / "trial.json").read_bytes()).hexdigest())
            self.assertEqual(info["attempt_timing"], timed)
            self.assertEqual(info["gpu_sha256"], hashlib.sha256(meta["gpu"]["uuid"].lower().encode()).hexdigest())
            self.assertEqual(info["pci_bus_id"], "00000000:ab:00.0")
            self.assertEqual(info["acknowledged_frames"], 2)
            for forbidden in (meta["gpu"]["uuid"], "argv", "loopback-neuro-worker", "profile.json"):
                self.assertNotIn(forbidden, json.dumps(result))

    def test_pipe_replay_checks_worker_sequence_arguments_and_metadata(self):
        root, meta = self.tracked("controlled", pipe=True, timed=True)
        info = panel.verify_panel(root, self.ref, compact=True)["trial"]
        self.assertTrue(info["pipe"])
        self.assertEqual(info["pipe_sequence"], 90)
        self.assertFalse(info["pipe_closed_at_exit"])
        _, state = self.tracked("controlled", timed=True)
        for override in (dict(pipe_sequence=70), dict(pipe_sequence=True), dict(pipe_sequence=2**63),
                         dict(pipe_closed_at_exit=0), dict(pipe=False), dict(pipe=1), dict(argv=state["argv"])):
            (root / "trial.json").write_text(json.dumps(dict(meta, **override)), encoding="ascii")
            with self.subTest(override=override), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref, compact=True)
        for key in ("pipe", "pipe_sequence", "pipe_closed_at_exit"):
            stripped = {k: v for k, v in meta.items() if k != key}
            (root / "trial.json").write_text(json.dumps(stripped), encoding="ascii")
            with self.subTest(missing=key), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref, compact=True)
        self.assertEqual(self.checker.call_count, 1)

    def test_trial_rejects_mismatched_metadata_or_corrupt_progress(self):
        root, meta = self.tracked("controlled", timed=True)
        for override in (dict(engine="s"), dict(run_mode="standalone"), dict(compact=False),
                         dict(argv=meta["argv"][:-1]), dict(attempt_timing=False),
                         dict(progress=False), dict(seconds=True), dict(batch=0),
                         dict(executable_sha256="unsafe"), dict(capture_sha256="unsafe"),
                         dict(timing_sha256="a"*64), dict(manifest_sha256="b"*64),
                         dict(stdout_sha256="a"*64), dict(counters=[]), dict(process_progress={}),
                         dict(attempt_profile={}), dict(gpu=dict(meta["gpu"], uuid="unsafe")),
                         dict(gpu=dict(meta["gpu"], index=True)),
                         dict(gpu=dict(meta["gpu"], driver_version="555.01\nprivate"))):
            (root / "trial.json").write_text(json.dumps(dict(meta, **override)), encoding="ascii")
            with self.subTest(field=next(iter(override))), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref, compact=True)
        (root / "trial.json").write_text(json.dumps(meta), encoding="ascii")
        for file in ("progress.log", "manifest.json", "receipt_ns.json"):
            path = root / file
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            with self.subTest(file=file), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref, compact=True)
            path.write_bytes(raw)
        (root / "receipt_ns.json").unlink()
        with self.assertRaises(ValueError):
            panel.verify_panel(root, self.ref, compact=True)
        self.checker.assert_not_called()

    def test_trial_rejects_ambiguous_metadata_and_unaccounted_tail(self):
        root, meta = self.tracked("controlled")
        path = root / "trial.json"
        path.write_text('{"engine":"s",' + json.dumps(meta)[1:], encoding="ascii")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            panel.verify_panel(root, self.ref, compact=True)
        timing = root / "receipt_ns.json"
        data = json.loads(timing.read_bytes())
        for ack in (0, 1, 513, True):
            timing.write_text(json.dumps(dict(data, acknowledged_frames=ack)), encoding="ascii")
            meta["timing_sha256"] = hashlib.sha256(timing.read_bytes()).hexdigest()
            path.write_text(json.dumps(meta), encoding="ascii")
            with self.subTest(ack=ack), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref, compact=True)
        self.checker.assert_not_called()

    def test_trial_rejects_foreign_srb_argv_and_unreported_log(self):
        root, meta = self.tracked("srb")
        for index, value in ((6, "example.org:5555"), (8, "unsafe"), (-1, "2")):
            args = meta["argv"].copy()
            args[index] = value
            (root / "trial.json").write_text(json.dumps(dict(meta, argv=args)), encoding="ascii")
            with self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref)
        (root / "trial.json").write_text(json.dumps(meta), encoding="ascii")
        (root / "progress.log").write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            panel.verify_panel(root, self.ref)
        self.checker.assert_not_called()

    def test_same_root_distinct_tiles_survive_union_but_reencoded_replay_fails(self):
        raw = proof("s", 0)
        first = self.sample("s", raw)
        second = self.sample("s", proof("s", 12))
        replay = self.sample("s", raw + bytes(1))
        pair = panel.verify_panels([first, second], self.ref)
        self.assertTrue(pair["passed"] and pair["exact_timing"])
        self.assertEqual(pair["unique_verified_solutions"], 2)
        result = panel.verify_panels([first, second, replay], self.ref)
        self.assertFalse(result["passed"])
        self.assertEqual(result["unique_verified_solutions"], 2)
        self.assertEqual(result["duplicates_between_captures"], 1)
        self.assertEqual(result["captures"][0]["solution_keys"], result["captures"][2]["solution_keys"])
        self.assertEqual(self.checker.call_count, 5)

    def test_legacy_rechecked_but_not_credited_twice(self):
        raw = proof("n", 0)
        old, fresh = self.sample("n", raw, legacy=True), self.sample("n", raw)
        result = panel.verify_panels([old, fresh], self.ref)
        self.assertFalse(result["passed"] or result["exact_timing"])
        self.assertEqual(result["unique_verified_solutions"], 1)
        self.assertEqual(result["captures"][0]["timing"], "legacy_rounded_s")
        self.assertIsNone(result["captures"][0]["receipt_ns"])
        self.assertEqual(result["captures"][1]["receipt_ns"], [19_999_999_999])

    def test_key_uses_both_roots_and_exact_rows_not_just_first_coordinates(self):
        key = panel._solution_key
        a, b = bytes(32), bytes([1]) * 32
        keys = {key(panel.HEADER, ((aa, (0, i)), (bb, (0, j))))
                for aa in (a, b) for bb in (a, b) for i in (1, 2) for j in (3, 4)}
        self.assertEqual(len(keys), 16)

    def test_rotated_job_reaches_checker_and_solution_identity(self):
        self.headers = {2: "aa" * 76}
        raw = proof("n", 0)
        result = panel.verify_panels([self.sample("n", raw),
                                      self.sample("n", raw, header=self.headers[2])], self.ref)
        self.assertTrue(result["passed"])
        self.assertEqual(result["unique_verified_solutions"], 2)

    def test_mixed_srb_compact_and_invalid_proof_not_credited(self):
        first, second = self.sample("s", proof("s", 0)), self.sample("n", proof("compact", 0))
        result = panel.verify_panels([first, second], self.ref, compact=True)
        self.assertTrue(result["passed"])
        self.assertEqual(result["unique_verified_solutions"], 2)
        self.checker.side_effect = lambda *a, **k: SimpleNamespace(returncode=1)
        failed = panel.verify_panels([first, second], self.ref, compact=True)
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["unique_verified_solutions"], 0)

    def test_reject_unsupported_job_or_stale_ns_sidecar(self):
        raw = proof("n", 0)
        for override in (dict(target=f"{1 << 211:064x}"), dict(cert_version=2),
                         dict(window_ns=20_000_000_001), dict(receipt_ns=[20_000_000_000]),
                         dict(receipt_ns=[19_999_999_999.0]), dict(receipt_ns=[-1]),
                         dict(receipt_ns=[]), dict(receipt_ns=[10]), dict(header="ff" * 75),
                         dict(raw_sha256=["00" * 32]), dict(schema="unknown")):
            root = self.sample("n", raw, **override)
            with self.subTest(override=override), self.assertRaises(ValueError):
                panel.verify_panel(root, self.ref)
        self.checker.assert_not_called()

    def test_srb_multiple_tiles_same_root(self):
        result = self.replay("s", [proof("s", 0), proof("s", 12)])
        self.assertTrue(result["passed"])
        self.assertEqual((result["unique_a_roots"], result["unique_solutions"]), (1, 2))
        self.assertEqual(self.checker.call_count, 2)

    def test_duplicate_solution_despite_different_serialization(self):
        raw = proof("s", 0)
        result = self.replay("s", [raw, raw + b"\0"])
        self.assertFalse(result["passed"])
        self.assertEqual((result["unique_raw_proofs"], result["unique_solutions"]), (2, 1))
        self.assertEqual(self.checker.call_count, 2)

    def test_neuro_requires_new_a_and_correct_geometry(self):
        self.assertTrue(self.replay("n", [proof("n", 0), proof("n", 16, 3)])["passed"])
        self.assertFalse(self.replay("n", [proof("n", 0), proof("n", 16)])["passed"])
        with self.assertRaises(ValueError):
            self.replay("s", [proof("n", 0)])

    def test_compact_requires_explicit_neuro_geometry(self):
        compact = proof("compact", 0)
        for mode, data, flag in (("n", compact, False), ("n", proof("n", 0), True),
                                 ("s", compact, True), ("compact", compact, True)):
            with self.subTest(mode=mode, flag=flag), self.assertRaises(ValueError):
                self.replay(mode, [data], compact=flag)
        self.checker.assert_not_called()
        checked = self.replay("n", [compact, proof("compact", 16, 3)], compact=True)
        self.assertTrue(checked["passed"])
        self.assertEqual(checked["shape"], (1536, 5120, 4096, 128))
        self.assertEqual(checked["verified"], 2)
        self.assertFalse(self.replay("n", [compact, proof("compact", 16)], compact=True)["passed"])

    def test_bad_manifest_or_extra_gzip_member(self):
        raw = proof("n", 0)
        for column, invalid in ((0, -1), (0, 21), (1, "bad"), (2, len(raw) - 1)):
            with self.subTest(column=column), self.assertRaises(ValueError):
                self.replay("n", [raw], lambda records, files: records[0].__setitem__(column, invalid))

        def append_member(records, files):
            files[Path("capture/p000.gz")] += gzip.compress(b"")

        with self.assertRaises(ValueError):
            self.replay("n", [raw], append_member)
        self.checker.assert_not_called()

    def test_checker_identity_and_rejection(self):
        with patch.object(panel, "CHECKER_SHA256", "0" * 64), self.assertRaises(ValueError):
            self.replay("n", [proof("n", 0)])
        self.checker.assert_not_called()
        self.checker.side_effect = lambda *a, **k: SimpleNamespace(returncode=0, stdout=b'{"verified":true}')
        self.assertFalse(self.replay("n", [proof("n", 0)])["passed"])


if __name__ == "__main__":
    unittest.main()
