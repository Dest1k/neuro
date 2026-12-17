"""Synthetic fixtures only. No miner or network required."""
import base64
import gzip
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import capture_panel_receipts as trial


class Socket:
    def __init__(self, packets):
        self.packets = iter(packets)
        self.replies = []

    def makefile(self, mode):
        return io.BytesIO(json.dumps(dict(id=1, method="mining.authorize",
                                        params=dict(wallet=trial.WALLET))).encode() + b"\n")

    def sendall(self, line):
        self.replies.append(json.loads(line))

    def settimeout(self, seconds):
        pass

    def recv(self, size):
        return next(self.packets)


def share(request, data):
    return json.dumps(dict(id=request, method="mining.submit",
                           params=dict(job_id=trial.JOB["job_id"],
                                       plain_proof=base64.b64encode(data).decode()))).encode() + b"\n"


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_fragmented_frame_and_late_receipt(self):
        first = share(2, bytes(100))
        second = share(3, gzip.compress(bytes([9]) * 100))
        sock = Socket([first[:3], first[3:], second, b""])
        with patch.object(trial.time, "perf_counter_ns", side_effect=[
                0, 0, 100, 100, 1_000_000_001, 1_000_000_001, 20_100_000_000,
                20_200_000_000, 20_200_000_000]):
            rows = trial.capture(sock, 20, self.work, drain=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual([r.get("id") for r in sock.replies], [1, None, 2, 3])
        self.assertEqual(gzip.decompress((self.work / "p000.gz").read_bytes()), bytes(100))
        self.assertFalse((self.work / "p001.gz").exists())
        sidecar = json.loads((self.work / "receipt_ns.json").read_bytes())
        self.assertEqual(sidecar["receipt_ns"], [1_000_000_001])
        self.assertEqual(sidecar["raw_sha256"], [rows[0][1]])

    def test_receive_boundary_coalesced_frames_and_rotated_header(self):
        stop = 20_000_000_000
        payloads = [share(i + 2, bytes([i]) * 100) for i in range(4)]
        sock = Socket([payloads[0], payloads[1] + payloads[2], payloads[3]])
        # An absolute clock above 2**53 ns must not round the last admitted ns.
        start = 1 << 56
        ticks = [0, 0, 0, 1, stop - 1, stop - 1, stop, stop]
        with patch.object(trial.time, "perf_counter_ns", side_effect=[start + t for t in ticks]):
            rows = trial.capture(sock, 20, self.work, header="AB" * 76)
        sidecar = json.loads((self.work / "receipt_ns.json").read_bytes())
        self.assertEqual([row[0] for row in rows], [0, 20, 20])
        self.assertEqual(sidecar["window_ns"], stop)
        self.assertEqual(sidecar["receipt_ns"], [0, stop - 1, stop - 1])
        self.assertEqual(sidecar["header"], "ab" * 76)
        self.assertEqual(sidecar["target"], trial.JOB["target"])
        self.assertEqual(sock.replies[1]["params"]["header"], sidecar["header"])
        self.assertEqual([r.get("id") for r in sock.replies], [1, None, 2, 3, 4, 5])
        self.assertFalse((self.work / "p003.gz").exists())

    def test_malformed_header_before_launch(self):
        for bad in ("aa" * 75, "ff" * 75 + "  ", "ZZ" * 76):
            with self.assertRaises(ValueError):
                trial.trial("n", "miner", 20, self.work / "unused", header=bad)
        self.assertFalse((self.work / "unused").exists())

    def test_repeated_raw_proof_under_different_compression(self):
        sock = Socket([share(2, bytes(100)) + share(3, gzip.compress(bytes(100)))])
        with self.assertRaisesRegex(ValueError, "repeated proof"):
            trial.capture(sock, 20, self.work)

    def test_reject_trailing_oversize_or_truncated_gzip(self):
        small = gzip.compress(bytes(100))
        for data in (small[:-1], small + b"bad", gzip.compress(bytes(trial.MAX_RAW + 1))):
            with self.assertRaises(ValueError):
                trial.decode(base64.b64encode(data))

    def test_invalid_timer_cannot_disable_the_worker_bound(self):
        for mode, seconds in (("n", 118), ("s", 121), ("n", 19)):
            with self.assertRaises(ValueError):
                trial.trial(mode, self.work, seconds, self.work / "unused")
        self.assertFalse((self.work / "unused").exists())

    def test_compact_uses_same_base_account_and_separate_journal(self):
        trial.command("n", "miner", 15555, self.work, batch=True)
        original = (self.work / "profile.json").read_bytes()
        cmd = trial.command("n", "miner", 15555, self.work, batch=True, compact=True)
        self.assertEqual(cmd, ["miner", "--config", "profile.json", "--compact", "--batch"])
        self.assertEqual((self.work / "profile.json").read_bytes(), original)
        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(trial, "capture", return_value=[]) as capture:
            listener.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 15555)
            proc = start.return_value.__enter__.return_value
            proc.wait.return_value = proc.poll.return_value = 0
            with self.assertRaisesRegex(ValueError, "journal"):
                trial.trial("n", "miner", 20, self.work / "missing", batch=True, compact=True)

            def launch(command, cwd, **kwargs):
                self.assertEqual(command, cmd)
                self.assertEqual((Path(cwd) / "profile.json").read_bytes(), original)
                (Path(cwd) / "probe.ledger.compact1536").write_bytes(b"fixture")
                return start.return_value

            start.side_effect = launch
            trial.trial("n", "miner", 20, self.work / "compact", batch=True, compact=True)
            self.assertTrue(capture.call_args.kwargs["compact"])
            self.assertEqual(json.loads((self.work / "compact/manifest.json").read_bytes()), ["n", 20, []])

    def test_compact_forbids_srb_unbatched_and_other_shapes(self):
        for mode, batch in (("s", True), ("s", False), ("n", False)):
            with self.assertRaises(ValueError):
                trial.trial(mode, "miner", 20, self.work / "unused", batch=batch, compact=True)
        self.assertFalse((self.work / "unused").exists())
        raw = struct.pack("<5Q", 1536, 5120, 4096, 128, 32) + bytes(8)
        self.assertEqual(trial.decode(base64.b64encode(raw), compact=True)[1], len(raw))
        wrong = struct.pack("<5Q", 1024, 8192, 4096, 128, 32) + bytes(8)
        with self.assertRaisesRegex(ValueError, "compact"):
            trial.decode(base64.b64encode(gzip.compress(wrong)), compact=True)

    def test_loopback_arguments_and_base_profile(self):
        vendor = trial.command("s", "vendor", 14444, self.work)
        self.assertIn("127.0.0.1:14444", vendor)
        miner = trial.command("n", "miner", 14444, self.work)
        self.assertIn("--wide", miner)
        self.assertNotIn("--batch", miner)
        self.assertIn("--batch", trial.command("n", "miner", 14444, self.work, batch=True))
        with self.assertRaises(ValueError):
            trial.trial("s", Path("unused"), 62, self.work / "unused", batch=True)
        self.assertFalse((self.work / "unused").exists())
        cfg = json.loads((self.work / "profile.json").read_bytes())
        self.assertEqual((cfg["pool_host"], cfg["rows"], cfg["cols"]), ("127.0.0.1", 1024, 1024))
