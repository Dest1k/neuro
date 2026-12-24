# SPDX-License-Identifier: MIT
"""Separate datagrams removed from the queue from observations returned to callers."""
from collections import deque
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import MAX_READ, SnapshotReader, _encode


def packet(sequence, *, stop=False):
    stats = dict(running=1, waiting=0, skipped_waiting=0, kv_ppm=0, iteration_index=sequence,
                 ctx_requests=0, ctx_tokens=0, generation_requests=1, generation_tokens=6,
                 elapsed_ns=1, is_dummy=0, iteration_wall_ns=100, frontend_lag_ns=0)
    return _encode(dict(version=1, generation=1, engine_index=0, sequence=sequence,
                        source_time_ns=100, kind="stop" if stop else "snapshot",
                        stats=None if stop else stats))


class Reader262(unittest.TestCase):
    def read_batch(self, packets):
        queued = deque(packets)

        def recv(size):
            if not queued:
                raise BlockingIOError
            return queued.popleft()[:size]

        with patch("bridge244.socket.socket") as socket:
            socket.return_value.recv.side_effect = recv
            with SnapshotReader("reader262", 1, clock=lambda: 100, wall_clock=lambda: 100) as reader:
                result = reader.read()
        self.assertFalse(queued)
        return result

    def test_stop_discards_valid_prefix_in_same_read(self):
        data = packet(1)
        self.assertEqual(len(self.read_batch([data]).observations), 1)
        result = self.read_batch([data, packet(2, stop=True)])
        self.assertEqual((result.error, result.snapshot, result.observations), ("stop", None, ()))

    def test_extra_datagram_consumed_but_entire_batch_discarded(self):
        data = [packet(i) for i in range(1, MAX_READ + 2)]
        self.assertEqual(len(self.read_batch(data[:-1]).observations), MAX_READ)
        result = self.read_batch(data)
        self.assertEqual((result.error, result.snapshot, result.observations), ("backlog", None, ()))


if __name__ == "__main__":
    unittest.main()
