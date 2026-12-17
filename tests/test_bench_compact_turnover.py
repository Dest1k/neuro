"""Check the loopback job replacement measurement with no socket or GPU."""

import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tools import bench_compact_turnover as bench


class Peer:
    def __init__(self, order):
        frames = [dict(id=1, method="mining.authorize",
                       params=dict(wallet=bench.trial.WALLET, type="v2"))]
        for request, index in enumerate(order, 2):
            frames.append(dict(id=request, method="mining.submit",
                               params=dict(job_id=f"job-{index}", plain_proof=str(request))))
        self.messages = b"".join(json.dumps(f).encode() + b"\n" for f in frames)
        self.replies = []
        self.writes = []

    def makefile(self, mode):
        return io.BytesIO(self.messages)

    def sendall(self, line):
        self.writes.append([json.loads(data) for data in line.splitlines()])
        self.replies.extend(self.writes[-1])

    def settimeout(self, seconds):
        pass


class TurnoverTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.order = [i for i in range(4) for _ in range(4)]

    def drive(self, peer, *, ack_first=False):
        def decode(data, cols, rows):
            self.assertEqual((cols, rows), (5120, 1536))
            return b"", {"root_a": data}
        with patch.object(bench.loop, "decode", decode):
            return bench.serve(peer, self.folder, time.monotonic() + 5, ack_first=ack_first)

    def test_change_before_ack_and_inflight(self):
        peer = Peer(self.order)
        self.assertEqual(self.drive(peer), self.order)
        notifications = [f["params"] for f in peer.replies if f.get("method") == "mining.notify"]
        self.assertEqual(len({n["header"] for n in notifications}), 5)
        self.assertEqual([int(n["target"], 16) for n in notifications], [1 << 235] * 4 + [1])
        for i in range(4):
            pos = next(p for p, frame in enumerate(peer.replies) if frame.get("id") == 4 + 4*i)
            self.assertEqual(peer.replies[pos-1]["params"], bench.job(i+1))
            self.assertEqual(peer.replies[pos+1]["id"], 5 + 4*i)

    def test_ack_and_replacement_in_one_write(self):
        peer = Peer(self.order)
        self.assertEqual(self.drive(peer, ack_first=True), self.order)
        double = [frames for frames in peer.writes if len(frames) > 1]
        self.assertEqual(len(double), 4)
        for i, (ack, replacement) in enumerate(double):
            self.assertEqual(ack["id"], 4 + 4*i)
            self.assertTrue(ack["result"])
            self.assertEqual(replacement["params"], bench.job(i+1))

    def test_older_after_newer(self):
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            self.drive(Peer([0, 0, 0, 1, 0]))

    def test_unissued(self):
        with self.assertRaisesRegex(ValueError, "unissued"):
            self.drive(Peer([0, 0, 1]))

    def test_exact_counters(self):
        counters = [5, 21145, 1299148800, 25, 16, 16, 0, 9, 0]
        bench.check_counts(counters, self.order)
        for i in range(len(counters)):
            with self.subTest(field=i), self.assertRaises(ValueError):
                bad = counters.copy()
                bad[i] += 1
                bench.check_counts(bad, self.order)

    def test_invalid_assignments(self):
        for order in [[False]+self.order[1:], self.order[:-2], self.order+[4], self.order+[0]]:
            with self.assertRaises(ValueError):
                bench.check_order(order)

    def test_checker_identity(self):
        checker = self.folder / "checker"
        checker.write_bytes(b"unknown")
        with self.assertRaisesRegex(ValueError, "unexpected reference checker"):
            bench.verify(self.folder, checker)


if __name__ == "__main__":
    unittest.main()
