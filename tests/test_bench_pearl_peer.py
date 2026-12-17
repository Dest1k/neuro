"""Offline loopback harness tests. All socket operations use in-memory doubles."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_pearl_peer as peer


if __package__:
    from .fleet_proof_fixture import fake_proof
else:
    from fleet_proof_fixture import fake_proof


def proof(root, cols=1024, rows=1024, **options):
    return fake_proof(root, rows, cols, **options).decode("ascii")


def frame(request, method, **params):
    return json.dumps(dict(id=request, method="mining." + method, jsonrpc="2.0", params=params)).encode() + b"\n"


def submit(request, encoded, job=peer.JOB["job_id"]):
    return frame(request, "submit", job_id=job, plain_proof=encoded)


class Wire:
    def __init__(self):
        self.ready = threading.Event()
        self.sent = []
        self.chunks = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        pass

    def bind(self, addr):
        self.address = addr

    def listen(self, n):
        self.count = n

    def getsockname(self):
        return ("127.0.0.1", 15001)

    def settimeout(self, seconds):
        self.timeout = seconds

    def accept(self):
        if not self.ready.wait(self.timeout):
            raise TimeoutError
        return self, ("127.0.0.1", 10000)

    def recv(self, size):
        return self.chunks.pop(0) if self.chunks else b""

    def sendall(self, data):
        self.sent.append(json.loads(data))


class PeerTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wire = Wire()
        self.factory = self.enterContext(patch.object(peer.socket, "socket", return_value=self.wire))

    def replay(self, data, cols=1024, wrong_wallet=False, rows=1024):
        self.wire.ready.clear()
        with peer.Peer(self.work, 2, cols, rows=rows) as p:
            conf = json.loads(p.profile.read_bytes())
            self.assertEqual(self.wire.address, ("127.0.0.1", 0))
            self.assertEqual((conf["pool_host"], conf["pool_port"], conf["tls"]), ("127.0.0.1", 15001, False))
            self.assertEqual((conf["backend"], conf["device"], conf["cols"]), ("cuda", 2, cols))
            self.assertEqual(conf["rows"], rows)
            self.assertTrue(conf["wallet"].startswith("fixture-"))
            auth = frame(1, "authorize", wallet="private" if wrong_wallet else conf["wallet"], type="v2")
            self.wire.chunks = [auth[:7], auth[7:] + data]
            self.wire.ready.set()
            p._thread.join(1)
            self.assertFalse(p._thread.is_alive())
        return p

    def test_target_ack_and_original_gzip(self):
        n = int(peer.NBITS, 16)
        self.assertEqual((n & 0x7fffff) << (8 * ((n >> 24) - 3)), 1 << 214)
        first, second = proof(11, 4096), proof(12, 4096)
        p = self.replay(submit(2, first) + submit(3, second), 4096)
        self.assertIsNone(p.error)
        self.assertEqual(len(p.receipts), 2)
        self.assertLessEqual(p.receipts[0][0], p.receipts[1][0])
        for i, original in enumerate((first, second)):
            ns, name = p.receipts[i]
            self.assertGreater(ns, 0)
            self.assertEqual(name, f"proof-{i+1}.b64")
            self.assertEqual((self.work / name).read_bytes(), original.encode())
        self.assertEqual([x.get("id") for x in self.wire.sent], [1, None, 2, 3])
        offer = self.wire.sent[1]
        self.assertEqual(offer["method"], "mining.notify")
        self.assertEqual(int(offer["params"]["target"], 16), 1 << 214)
        self.assertEqual(offer["params"]["cert_version"], 3)
        self.assertTrue(self.wire.sent[-1]["result"])

    def test_compact_launch_and_both_openings(self):
        good = proof(1, 5120, 1536)
        for bad in (proof(2, 5120, 1024), proof(2, 5120, 1536, b_count=15)):
            with tempfile.TemporaryDirectory() as work:
                self.work = Path(work)
                p = self.replay(submit(2, good) + submit(3, bad), cols=5120, rows=1536)
                self.assertEqual(p.error, "invalid_proof")
                self.assertEqual(len(p.receipts), 1)
                self.assertEqual(p.geometry.panel_mode, "compact")

    def test_repeat_a_root_not_acknowledged(self):
        p = self.replay(submit(2, proof(3)) + submit(3, proof(3, b_marker=3)))
        self.assertEqual(p.error, "duplicate_proof")
        self.assertEqual(len(p.receipts), 1)
        self.assertEqual(len(self.wire.sent), 3)

    def test_invalid_frame_cases(self):
        for data, error in ((submit(2, proof(2, 2048)), "invalid_proof"),
                            (submit(1, proof(4)), "protocol"), (b"{private\n", "invalid_frame"),
                            (submit(2, "private", "other"), "wrong_job"), (b"partial", "truncated")):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as work:
                self.work = Path(work)
                p = self.replay(data)
                self.assertEqual(p.error, error)
                self.assertFalse(p.receipts)

    def test_bad_authorization(self):
        self.assertEqual(self.replay(b"", wrong_wallet=True).error, "authorization")
        self.assertFalse(self.wire.sent)

    def test_count_bound(self):
        with patch.object(peer, "MAX_PROOFS", 1):
            p = self.replay(submit(2, proof(1)) + submit(3, proof(2)))
        self.assertEqual(p.error, "proof_limit")
        self.assertEqual(len(p.receipts), 1)
        self.assertFalse((self.work / "proof-2.b64").exists())

    def test_session_timeout_and_no_overwrite(self):
        with patch.object(peer, "TIMEOUT", 0), peer.Peer(self.work, 0) as p:
            p._thread.join(1)
        self.assertEqual(p.error, "timeout")
        previous = p.profile.read_bytes()
        with self.assertRaises(FileExistsError), peer.Peer(self.work, 1):
            self.fail("overwrote a profile")
        self.assertEqual(previous, p.profile.read_bytes())


if __name__ == "__main__":
    unittest.main()
