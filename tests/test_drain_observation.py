"""Local regular files only. The reader must observe the end of the exact ACK."""

import hashlib
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from drain_observation import checked_read, observe


def ack(seq):
    return f"NDRAIN2 {seq} 10 0 0 0 20 0 {'a' * 32}\n".encode()


def record(line, stamp=25):
    return {
        "read_ns": stamp,
        "end_offset": len(line),
        "line_sha256": hashlib.sha256(line).hexdigest(),
    }


class ObservationTests(unittest.TestCase):
    def test_exact_record(self):
        line = ack(4)
        self.assertEqual(checked_read(line + ack(5), record(line), 4, 25, 30), 25)
        for bad in (
            None,
            record(line[:-1]),
            record(line, 24),
            record(line, 31),
            record(line, True),
            record(ack(5)),
            record(line) | {"end_offset": True},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                checked_read(line, bad, 4, 25, 30)
        with self.assertRaises(ValueError):
            checked_read(ack(5), record(ack(5)), 4, 25, 30)
        joined = line[:-1] + b"\rNPROG1 30 0 0\n"
        with self.assertRaises(ValueError):
            checked_read(joined, record(joined), 4, 25, 30)

    def reader(self):
        if sys.platform != "linux":
            self.skipTest("Linux inotify required")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "output"
        writer = self.enterContext(path.open("wb", buffering=0))
        writer.write(ack(1))
        reader = self.enterContext(observe({"0": path}))
        reader.arm()
        return reader, writer, path

    def test_renewal_cannot_replace_missing_first_ack(self):
        reader, writer, _ = self.reader()
        writer.write(ack(5))
        reads = {}
        reader.wait(0.01, {"0": 4}, reads)
        self.assertEqual(reads, {})

    def test_notifications_survive_heartbeat_boundary(self):
        reader, writer, path = self.reader()
        reads = {}
        writer.write(ack(4))
        # Consume the kernel notification, then exhaust the first heartbeat.
        with patch(
            "drain_observation.time.perf_counter_ns", side_effect=[0, 0, 50_000_000]
        ):
            reader.wait(0.05, {"0": 4}, reads)
        self.assertFalse(reads)
        reader.wait(0.02, {"0": 4}, reads)
        checked_read(path.read_bytes(), reads["0"], 4, 20, time.perf_counter_ns())

    def test_waiting_client_returns_immediately_after_last_ack(self):
        reader, writer, _ = self.reader()
        writer.write(ack(4))
        reads = {}
        with patch("drain_observation.time.sleep") as sleep:
            reader.wait(0.1, {"0": 4}, reads, return_when_ready=True)
        self.assertIn("0", reads)
        sleep.assert_not_called()

    def test_fragmented_and_coalesced_lines(self):
        reader, writer, path = self.reader()
        reads = {}
        # The target spans the 64 KiB boundary. A prefix without LF is insufficient.
        writer.write(b"x" * 65529 + b"\n" + ack(4)[:-1])
        reader.wait(0.02, {"0": 4}, reads)
        self.assertFalse(reads)
        before = time.perf_counter_ns()
        writer.write(b"\n" + ack(5))
        reader.wait(0.02, {"0": 4}, reads)
        stamp = checked_read(
            path.read_bytes(), reads["0"], 4, before, time.perf_counter_ns()
        )
        self.assertEqual(stamp, reads["0"]["read_ns"])
        self.assertEqual(reads["0"]["end_offset"], path.stat().st_size - len(ack(5)))
        reader.arm()
        writer.write(ack(8))
        next_reads = {}
        reader.wait(0.02, {"0": 8}, next_reads)
        checked_read(
            path.read_bytes(), next_reads["0"], 8, stamp, time.perf_counter_ns()
        )


if __name__ == "__main__":
    unittest.main()
