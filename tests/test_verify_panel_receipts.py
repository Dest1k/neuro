"""Synthetic panel envelopes and a stubbed official checker, all in memory."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_panel_receipts as panel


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
        self.assertEqual(args["--header-hex"], bytes((11 + 7*i) % 256 for i in range(76)).hex())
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
