from dataclasses import fields, replace
import unittest

from fastlife import CAP, LAG, SCALE, TTL, Fast, Guard, Ordinary, Phase, Sample, Stopped, confirmed

MS = 1_000_000
G = Guard(("vm", "boot", "attempt", "regulator", "monitor"), 10_000 * MS, 150 * MS, 20_200, 20_200)
F = Fast(True, True, 19970, 0, 19970 * SCALE, CAP * SCALE, 23_000 * MS, 25_000 * MS, 700 * MS)
S = Stopped(True, True, True, True, True, True)
O = Ordinary(True, True, True, True, 2000, 2000 * SCALE)


def sample(ms, guard=G, **changes):
    return replace(Sample(guard, (ms - 10) * MS, 11 * MS, 11 * MS, True, True, True, True), **changes)


def start(status=F, guard=G, **changes):
    return confirmed(guard, 20 * MS, sample(20, guard, **changes), status, admitted=True)


A = start()
B = A.alarm(300 * MS)
Q = B.see(340 * MS, sample(340), S)
H = Q.handover(350 * MS, G, current=True)


class Lifecycle(unittest.TestCase):
    def test_normal_handover(self):
        self.assertEqual(A.phase, Phase.FAST)
        still = A.see(300 * MS, sample(300), replace(F, alarm=1000 * MS))
        self.assertEqual(still.phase, Phase.FAST)
        stop = still.see(500 * MS, sample(500), replace(F, lower=0))
        self.assertEqual(stop.phase, Phase.STOP)
        quiet = stop.see(850 * MS, sample(850), S)
        handover = quiet.handover(860 * MS, G, current=True)
        end = handover.see(1220 * MS, sample(1220), O)
        self.assertEqual(end.phase, Phase.ORDINARY)
        self.assertFalse(any(s.gpu for s in (A, still, stop, quiet, handover, end)))

    def test_source_loss_and_wrong_rate(self):
        for key, value in (("source", False), ("sole", 1), ("slew", 19899), ("drift", 100), ("rate_scaled", 19970 * SCALE + 1),
                           ("rate_scaled", CAP * SCALE + 1), ("rate_scaled", -1),
                           ("relative_scaled", CAP * SCALE + 1),
                           ("rate_scaled", False), ("rate_scaled", 0), ("upper", LAG + 1),
                           ("lower", -1), ("lower", F.upper + 1)):
            self.assertEqual(A.see(100 * MS, sample(100), replace(F, **{key: value})).phase, Phase.STOP)
        self.assertEqual(start(replace(F, upper=LAG)).phase, Phase.FAST)

    def test_stale_either_clock_or_reference(self):
        for kw in (dict(mono_age=TTL), dict(boot_age=TTL), dict(continuous=False),
                   dict(independent=False), dict(access_open=False), dict(current=False),
                   dict(start=0), dict(start=100*MS), dict(boot_age=0)):
            self.assertEqual(A.see(100 * MS, sample(100, **kw), F).phase, Phase.STOP)
        self.assertEqual(A.see(100 * MS, sample(100), None).phase, Phase.STOP)

    def test_watchdog_does_not_depend_on_new_packets(self):
        self.assertEqual(A.alarm(A.due).phase, Phase.STOP)
        self.assertEqual(A.see(A.due, sample(700), replace(F, alarm=900 * MS)).phase, Phase.STOP)
        self.assertEqual(B.see(320 * MS, sample(320), F).phase, Phase.CHECK)
        self.assertEqual(B.alarm(320 * MS).phase, Phase.CHECK)

    def test_pin_smaller_qualified_speed(self):
        guard = replace(G, slew=19790)
        accepted = start(replace(F, slew=19790, rate_scaled=19790 * SCALE), guard=guard)
        self.assertEqual(accepted.phase, Phase.FAST)
        self.assertEqual(accepted.see(100 * MS, sample(100, guard), F).phase, Phase.STOP)
        self.assertEqual(accepted.see(100 * MS, sample(100), F).phase, Phase.FOREIGN)

    def test_expiry_counts_accelerated_clock(self):
        due = sample(20).expires(20 * MS)
        self.assertLess(due, 20 * MS + TTL - 11 * MS)
        self.assertEqual(start(replace(F, alarm=due-G.brake)).phase, Phase.STOP)
        self.assertEqual(start(replace(F, alarm=due-G.brake-1)).phase, Phase.FAST)
        self.assertEqual(start(guard=replace(G, end=F.alarm + G.brake)).phase, Phase.STOP)

    def test_crossing_uses_uncertainty_brake_and_ceiling(self):
        # 16.968 ms / 20200 ppm = 840 ms from measurement start.
        self.assertEqual(start(replace(F, lower=16_968_000)).phase, Phase.STOP)
        self.assertEqual(start(replace(F, lower=16_968_001)).phase, Phase.FAST)
        self.assertEqual(start(guard=replace(G, brake=TTL)).phase, Phase.STOP)

    def test_identity_change_cannot_issue_handover(self):
        for idx in range(len(G.scope)):
            scope = list(G.scope)
            scope[idx] = "different"
            other = replace(G, scope=tuple(scope))
            lost = A.see(300 * MS, sample(300, other), F)
            self.assertEqual(lost.phase, Phase.FOREIGN)
            self.assertEqual(lost.see(340 * MS, sample(340), S).phase, Phase.FOREIGN)
            with self.assertRaises(ValueError):
                Q.handover(350 * MS, other, current=True)

    def test_stop_not_confirmed(self):
        for field in fields(S):
            missing = replace(S, **{field.name: False})
            self.assertEqual(B.see(340 * MS, sample(340), missing).phase, Phase.CHECK)
        for state in (A, B, B.alarm(320 * MS), H):
            with self.assertRaises(ValueError):
                state.handover(400 * MS, G, current=True)
        with self.assertRaises(ValueError):
            Q.handover(Q.due, G, current=True)
        with self.assertRaises(ValueError):
            Q.handover(400 * MS, G, current=False)

    def test_lost_receipt_can_only_verify(self):
        lost = H.alarm(400 * MS)
        self.assertEqual(lost.phase, Phase.UNKNOWN)
        state = lost.see(500 * MS, sample(500), S)
        self.assertEqual(state.phase, Phase.UNKNOWN)
        with self.assertRaises(ValueError):
            state.handover(550 * MS, G, current=True)
        for receipt in (replace(O, fast_disabled=False), replace(O, sole=False),
                        replace(O, slew=19898), replace(O, actual_slew_scaled=2000 * SCALE + 1)):
            self.assertEqual(state.see(600 * MS, sample(600), receipt).phase, Phase.UNKNOWN)
        self.assertEqual(state.see(600 * MS, sample(600), O).phase, Phase.ORDINARY)

    def test_missing_authority_or_guard(self):
        self.assertEqual(confirmed(G, 20 * MS, sample(20), F, admitted=None).phase, Phase.CHECK)
        for change in (dict(scope=("",)*5), dict(brake=0), dict(local_ppm=19999),
                       dict(closing_ppm=19999), dict(end=True)):
            with self.assertRaises(ValueError):
                replace(G, **change)
        with self.assertRaises(ValueError):
            A.alarm(A.now - 1)
