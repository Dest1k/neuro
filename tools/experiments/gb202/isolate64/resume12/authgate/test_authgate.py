"""Все метки, идентификаторы и свидетельства синтетические."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authgate as a

NS, MS = a.NS, a.MS
SCOPE = (10, 20, 30, 40)
START = 100 * NS
W = a.Witness(SCOPE, START, START + 5 * NS, True, True, True, True, True)


def stamp(t):
    return 1_800_000_000 * NS + t, t, t + 5 * NS


def ntp(t):
    return ((t + 2208988800 * NS) * 2**32 + NS - 1) // NS


def sample(phase, index, offset=13 * NS, rtt=40 * MS, shift=0):
    t = START + ((10 if phase == a.BEFORE else 50) + index * 3) * NS + shift
    n = ntp(stamp(t)[0] + offset)
    return a.Observation(SCOPE, phase, index, phase * 10 + index,
                         stamp(t - 20 * MS), stamp(t - 10 * MS), stamp(t),
                         stamp(t + MS), stamp(t + rtt + 20 * MS),
                         stamp(t)[0] + rtt, n, n, 0, 0, 2, 0, 4, a.REQUIRED)


def pair(phase=a.BEFORE, **kwargs):
    return tuple(sample(phase, i, **kwargs) for i in (1, 2))


P = pair()


def run(rows=P, w=W, scope=SCOPE, phase=a.BEFORE, now=None):
    if now is None:
        now = stamp(rows[1].send[1] + 600 * MS)
    return a.evaluate(w, scope, phase, rows, now)


class Auth1(unittest.TestCase):
    def denied(self, *args, **kwargs):
        result = run(*args, **kwargs)
        self.assertTrue(result.error)
        self.assertFalse(result.bounds)
        self.assertIsNone(result.continuation)

    def test_both_phases(self):
        before = run()
        self.assertEqual(before.error, "")
        self.assertEqual(before.bounds, ((12_832_000_000, 13_128_000_001, 128 * MS),) * 2)
        after = run(pair(a.SWITCH), before.continuation, phase=a.SWITCH)
        self.assertEqual(after.bounds, before.bounds)
        self.assertIsNone(after.continuation)
        self.denied(w=after.continuation)

    def test_scope_and_explicit_proof(self):
        self.denied(w=None)
        for field in ("auth1", "isolated", "independent_return", "active", "unspent"):
            for value in (False, None, 1):
                self.denied(w=replace(W, **{field: value}))
        for i in range(4):
            other = SCOPE[:i] + (99,) + SCOPE[i+1:]
            self.denied(scope=other)
            self.denied((P[0], replace(P[1], scope=other)))
            self.denied(w=replace(W, scope=other))
        for flag in a.REQUIRED:
            self.denied((replace(P[0], confirmed=a.REQUIRED - {flag}), P[1]))

    def test_endpoints(self):
        for offset in (-10 * NS, 0, 168 * MS, 30 * NS - 128 * MS):
            self.denied(pair(offset=offset))
        self.assertEqual(run(pair(offset=168 * MS + 1)).bounds[0][0], 1)
        self.assertEqual(run(pair(offset=30 * NS - 128 * MS - 1)).bounds[0][1], 30 * NS)

    def test_outward_rounding(self):
        # Сумма 16385/131072 с округляется вверх, затем прибавляются 3 мс.
        rows = tuple(replace(x, delay=1, dispersion=8192) for x in P)
        self.assertEqual(run(rows).bounds[0][2], 128_007_630)
        for delta in (0, 1):
            rows = pair(offset=30 * NS - 128_007_630 - 1 + delta)
            rows = tuple(replace(x, delay=1, dispersion=8192) for x in rows)
            self.assertEqual(bool(run(rows).error), bool(delta))

    def test_touch_and_overlap(self):
        width = 296 * MS + 1
        for delta in (0, 1):
            self.denied((P[0], sample(1, 2, 13 * NS + width + delta)))
        self.assertFalse(run((P[0], sample(1, 2, 13 * NS + width - 1))).error)

    def test_rtt_and_centre(self):
        self.assertFalse(run(pair(rtt=460 * MS)).error)
        self.denied(pair(rtt=460 * MS + 1))
        self.denied(pair(rtt=MS))
        # T3 − T2 = RTT. Центр с поправкой на отправку выходит из интервала.
        n3 = ntp(P[0].send[0] + 13 * NS + 40 * MS)
        self.denied((replace(P[0], n3=n3), P[1]))

    def test_invalid_wire_numbers(self):
        for key, values in {"delay": (-1, 2**31), "dispersion": (-1, 2**32),
                            "nonce": (-1, 2**64, False), "version": (3, 4.0),
                            "leap": (1, 2, 3), "stratum": (0, 15, True),
                            "n2": (0, P[0].n3 + 1), "n3": (2**64, None)}.items():
            for value in values:
                self.denied((replace(P[0], **{key: value}), P[1]))

    def test_preparation_and_age(self):
        r, s = P
        t = r.send[1]
        self.denied((replace(r, prep=stamp(t - 740 * MS)), s))
        self.denied((replace(r, ready=stamp(t + 1)), s))
        self.denied((replace(r, read=stamp(t + a.TTL)), s))
        self.assertFalse(run((replace(r, prep=stamp(t - 740 * MS + 1)), s)).error)
        now = s.send[1] + a.TTL
        self.assertFalse(run(now=stamp(now - 1)).error)
        self.denied(now=stamp(now))
        self.denied(now=stamp(s.read[1] - 1))

    def test_discontinuity(self):
        for field in ("posted", "read"):
            for i, limit in ((0, 3 * MS), (2, MS)):
                stamp0 = list(getattr(P[0], field))
                stamp0[i] += limit
                self.denied((replace(P[0], **{field: tuple(stamp0)}), P[1]))
        self.denied((replace(P[0], send=(True, 1, 2)), P[1]))
        t = P[1].send[1] + a.TTL - 1
        self.denied(now=(stamp(t)[0], t, stamp(t)[2]+1))

    def test_elapsed_across_gaps(self):
        def moved(t, delay):
            return t[0], t[1], t[2] + delay

        def delayed(row, delay):
            return replace(row, **{k: moved(getattr(row, k), delay)
                                   for k in ("prep", "ready", "send", "posted", "read")})

        # Every probe is internally valid. A discontinuity fits between them.
        for delay in (MS, 90 * NS):
            now = moved(stamp(P[1].send[1] + 600 * MS), delay)
            self.denied((P[0], delayed(P[1], delay)), now=now)
        # Both SWITCH probes drift together from the BEFORE origin.
        switch = tuple(delayed(r, 90 * NS) for r in pair(a.SWITCH))
        self.denied(switch, run().continuation, phase=a.SWITCH,
                    now=moved(stamp(switch[1].send[1] + 600 * MS), 90 * NS))
        self.denied(w=replace(W, start_boot=True))
        self.assertFalse(run(w=replace(W, start_boot=W.start_boot - MS + 1)).error)

    def test_pause(self):
        shift = P[0].read[1] + 2150 * MS - P[1].prep[1]
        self.assertFalse(run((P[0], sample(1, 2, shift=shift))).error)
        self.denied((P[0], sample(1, 2, shift=shift-1)))

    def test_stage_deadlines(self):
        for phase, witness, limit in ((1, W, 32), (2, run().continuation, 88)):
            end = START + limit * NS
            shift = end - 500 * MS - pair(phase)[1].send[1]
            rows = pair(phase, shift=shift)
            self.assertFalse(run(rows, witness, SCOPE, phase, stamp(end-1)).error)
            self.denied(rows, witness, SCOPE, phase, stamp(end))
            # BOOTTIME reaches the deadline 1 ns ahead of MONOTONIC.
            self.denied(rows, replace(witness, start_boot=W.start_boot - 1),
                        SCOPE, phase, stamp(end-1))

    def test_sequence_and_reuse(self):
        nxt = run().continuation
        self.denied(w=nxt)
        self.denied(pair(2), phase=2)
        self.denied(P, nxt, phase=2)
        self.denied(P[::-1])
        self.denied((P[0], replace(P[1], nonce=P[0].nonce)))
        t, u = pair(2)
        self.denied((t, replace(u, nonce=P[0].nonce)), nxt, phase=2)
        self.denied(pair(2, shift=-40 * NS), nxt, phase=2)
        self.denied(pair(2), replace(nxt, active=False), phase=2)
        self.denied(pair(2), replace(nxt, previous=((1, 2, 3),) * 2), phase=2)
        self.denied((P[0],), now=P[1].read)
        self.denied(P + (P[1],), now=P[1].read)


if __name__ == "__main__":
    unittest.main()
