"""Synthetic fixtures only. No miner or network required."""
import base64
import gzip
import io
import json
from pathlib import Path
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
        with patch.object(trial.time, "perf_counter",
                          side_effect=[0, 0, .1, 1, 1, 20.1, 20.2, 20.2]):
            rows = trial.capture(sock, 20, self.work, drain=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual([r.get("id") for r in sock.replies], [1, None, 2, 3])
        self.assertEqual(gzip.decompress((self.work / "p000.gz").read_bytes()), bytes(100))
        self.assertFalse((self.work / "p001.gz").exists())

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
