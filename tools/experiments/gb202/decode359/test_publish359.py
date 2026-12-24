# SPDX-License-Identifier: MIT
"""Synthetic writers, ingress and clocks only. No pipes or hardware."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
if __package__:
    from .publish359 import Publisher, Warm
    from .probe359 import Engine, Gateway, Plan, Safety, Snapshot, Stream
else:
    from publish359 import Publisher, Warm
    from probe359 import Engine, Gateway, Plan, Safety, Snapshot, Stream


MS = 1_000_000
NOW, STOP = 1000 * MS, 1005 * MS
ZERO = (0, 0, 0, 0)
PLAN = Plan("trial", 1, "r43-run", ("a",), 1, MS, 1500 * MS, 5 * MS,
            ttft_ns=980 * MS, gap_ns=20 * MS, response_ns=1200 * MS)
SAMPLE = Snapshot(
    Gateway(999 * MS, 1013 * MS, 1, PLAN.rids, True, True),
    Engine(998 * MS, 1011 * MS, "r43-run", 1, 0, 0, 0, 1, 8, False, 820, True),
    Safety(NOW, 1022 * MS, "trial", True, True, STOP),
    (Stream(997 * MS, 1012 * MS, "a", 10 * MS, 20 * MS, 980 * MS,
            995 * MS, 15 * MS, 1020 * MS, True),))


GEN = tuple(str(i) * 32 for i in range(4))
LINES = tuple(f"NPREP1 2 {NOW - MS} {gen}\n".encode() for gen in GEN)


def hold(seq, ms, gen=GEN[0]):
    ts = ms * MS
    return Warm(seq, ts, ts + 348 * MS, 0, False,
                f"NDRAIN2 {seq} {ts+1} 0 0 0 {ts+2} 0 {gen}\n".encode())


WARM = tuple((hold(2, 980, gen),) for gen in GEN)


class Writer:
    active = True
    sequence = 2
    on_send = None

    def __init__(self):
        self.calls = []

    def send(self, decision, *, retries):
        assert retries == 0
        self.calls.append((decision.permille, decision.release))
        if self.on_send:
            self.on_send(decision)
        self.sequence += 1
        return self.sequence


class TestPublication(unittest.TestCase):
    def setup_trial(self, width=1, armed=None):
        self.closed = 0
        self.now = NOW
        self.writers = tuple(Writer() for _ in range(4))

        def close():
            self.closed += 1

        return Publisher(replace(PLAN, width=width), self.writers, GEN,
                         clock=lambda: self.now, close_all=close,
                         armed=armed or (lambda op, stop: op == PLAN.operation and stop == STOP))

    def held(self):
        for w in self.writers:
            self.assertEqual(w.calls[-1], (0, True))
            self.assertEqual(w.calls.count((0, True)), 1)

    def test_widths_and_no_retry(self):
        for width in (1, 2, 4):
            trial = self.setup_trial(width)
            result = trial.publish(SAMPLE, LINES[:width], WARM[:width])
            self.assertEqual(result.duty, (1,) * width + (0,) * (4 - width))
            self.assertEqual(result.until_ns, STOP)
            self.assertEqual(tuple(w.duty for w in trial.writes), result.duty)
            for write in trial.writes:
                self.assertEqual((write.begin_ns, write.end_ns, write.sequence), (NOW, NOW, 3))
            self.assertEqual(trial.publish(SAMPLE, LINES[:width], WARM[:width]).duty, ZERO)
            self.assertEqual(trial.revoke().duty, ZERO)
            self.held()
            self.assertEqual(len(trial.writes), 8)
            self.assertEqual(self.closed, 0)

    def test_prepared_identity_sequence_and_timestamps(self):
        for lines in ((), (LINES[1],), (LINES[0][:-1],), (LINES[0] * 2,),
                      (LINES[0].replace(b" 2 ", b" 3 "),),
                      (LINES[0].replace(str(NOW - MS).encode(), str(NOW + 1).encode()),),
                      (LINES[0].replace(str(NOW - MS).encode(), b"1"),)):
            trial = self.setup_trial()
            with self.assertRaises(ValueError):
                trial.publish(SAMPLE, lines, WARM[:1])
            self.assertEqual(self.closed, 1)
            trial.publish(SAMPLE, LINES[:1], WARM[:1])
            self.held()
            self.assertEqual(len(trial.writes), 4)

    def test_gate_rejection_and_no_external_bound(self):
        for sample in (None, replace(SAMPLE, safety=replace(SAMPLE.safety, stop_by_ns=None))):
            trial = self.setup_trial()
            self.assertEqual(trial.publish(sample, LINES[:1], WARM[:1]).duty, ZERO)
            self.held()
        trial = self.setup_trial(armed=lambda *_: 1)
        self.assertEqual(trial.publish(SAMPLE, LINES[:1], WARM[:1]).duty, ZERO)
        self.held()

    def test_early_preparation_requires_unbroken_warm_chain(self):
        lines = (f"NPREP1 2 {30 * MS} {GEN[0]}\n".encode(),)
        a, b, c, d = (hold(2, 20), hold(3, 340), hold(4, 660), hold(5, 980))
        trial = self.setup_trial()
        self.writers[0].sequence = 5
        self.assertEqual(trial.publish(SAMPLE, lines, ((a, b, c, d),)).duty, (1, 0, 0, 0))
        self.assertEqual(trial.writes[0].sequence, 6)
        trial.revoke()
        for chain in ((a, c, d), (a, b, c), (a, hold(3, 370), c, d),
                      (a, replace(b, release=True), c, d), (a, replace(b, duty=1), c, d),
                      (a, b, hold(4, 660, GEN[1]), d), (a, b, c, replace(d, expires_ns=STOP)),
                      (a, b, c, replace(d, ack=d.ack.replace(b" 0 0 0 ", b" 1 1 1 ")))):
            trial = self.setup_trial()
            self.writers[0].sequence = 5
            with self.assertRaises(ValueError):
                trial.publish(SAMPLE, lines, (chain,))
            self.held()
            self.assertEqual(self.closed, 1)

    def test_uncertain_second_write_and_failed_hold(self):
        for fail_hold in (False, True):
            trial = self.setup_trial(4)

            def fault(frame):
                if frame.permille or fail_hold:
                    raise OSError("unknown outcome")

            self.writers[1].on_send = fault
            with self.assertRaises(OSError):
                trial.publish(SAMPLE, LINES, WARM)
            self.assertIsNone(trial.writes[1].sequence)
            self.assertEqual(self.closed, 1)
            self.assertEqual([len(w.calls) for w in self.writers], [2, 2, 1, 1])
            self.held()
            trial.revoke()
            self.assertEqual(self.closed, 1)

    def test_time_violation_during_write(self):
        for at in (STOP, NOW - 1, True):
            trial = self.setup_trial(4)
            self.writers[0].on_send = lambda frame: setattr(self, "now", at)
            with self.assertRaises(TimeoutError):
                trial.publish(SAMPLE, LINES, WARM)
            self.held()
            self.assertEqual(self.closed, 1)
            self.assertEqual(sum(r.duty for r in trial.writes), 1)

    def test_revoke_before_and_during_send(self):
        trial = self.setup_trial(4)
        trial.revoke()
        self.assertEqual(trial.publish(SAMPLE, LINES, WARM).duty, ZERO)
        self.held()
        trial = self.setup_trial(4)
        with ThreadPoolExecutor(1) as pool:
            def ingress(frame):
                if frame.permille:
                    pool.submit(trial.revoke)
                    self.assertTrue(trial._stop.wait(1))

            self.writers[0].on_send = ingress
            self.assertEqual(trial.publish(SAMPLE, LINES, WARM).duty, ZERO)
        self.held()
        self.assertEqual(sum(r.duty for r in trial.writes), 1)
        self.assertEqual(self.closed, 0)


if __name__ == "__main__":
    unittest.main()
