"""Offline examples, with artificial worker events and a local clock in ns."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from fleet_drain import _record_bytes
from bench_resident_loopback import _check_hold_ack


GEN = '0a' * 16
FIRST = b'NRESUME1 1 98 50 0\n'
HOLD = f'NDRAIN2 2 145 99 100 140 150 122880 {GEN}\n'.encode()


def observe(drain, received):
    # Simulated request after a completed panel. The second panel was
    # already in flight. Its completion must precede the worker's ACK.
    commands = {1: (10, 20, 1000), 2: (100, 110, 0)}
    frame = dict(start_ns=100, end_ns=110, writes={'0': [101, 109]})
    events, snapshots = _record_bytes(FIRST + drain, commands, generation=GEN)
    if 2 not in snapshots or not snapshots[2]:
        raise ValueError('missing current drain or work')
    seen, _, _, done, ack = events[2]
    _check_hold_ack(frame, '0', seen, ack)
    # This fixture defines expiry explicitly. A worker-side timestamp
    # alone cannot tell when the client received the line.
    if not done or not ack <= received < 350000101:
        raise ValueError('inconsistent or expired capture')


BAD = (
    (HOLD.replace(GEN.encode(), b'aa' * 16), 160),
    (b'', 160),
    (HOLD.replace(b'2 145', b'3 145'), 160),
    (HOLD[:-1], 160),
    (HOLD, 149),
    (HOLD, 350000101),
    (HOLD.replace(b'140 150', b'160 150'), 160),
    (b'NDRAIN1 2 145 99 100 140 150\n', 160),
)


class DemandReceipt(unittest.TestCase):
    def test_tail_complete(self):
        observe(HOLD, 160)

    def test_no_current_receipt(self):
        for line, received in BAD:
            with self.subTest(line=line, received=received):
                with self.assertRaises((ValueError, RuntimeError)):
                    observe(line, received)


if __name__ == '__main__':
    unittest.main()
