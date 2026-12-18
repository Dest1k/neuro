"""Pure in-memory probe and listener simulation. No external fixtures."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from zero_probe_guard import Accepted, Flow, Probe, ProbeGuard, Revoked


def probe(i):
    return Probe(Flow(1, 7, 1000+i, 7, 9000), 100+i, 20)


A, B, C, D = map(probe, range(4))


def event(p, n=1, t=4):
    return Accepted(n, 10, t, p.flow, 200+n)


class Simulation(unittest.TestCase):
    def setUp(self):
        self.plan((1,))

    def plan(self, plan):
        self.g = ProbeGuard(10, 20, 1, 7, 9000, 1, 100, plan)

    def rejected(self, func, *args):
        with self.assertRaises(Revoked):
            func(*args)
        self.assertEqual(self.g.phase, "revoked")
        with self.assertRaises(Revoked):
            self.g.arm(80, (D,), 90)

    def ready(self):
        self.g.arm(2, (A,), 30)
        self.g.connected_probe(3, A)
        self.g.accept(5, event(A))

    def test_single(self):
        self.ready()
        self.assertEqual(self.g.begin_http(6, 10, 20, 1, 0), ((100, 201, 4),))
        self.g.finish_wave(7, 10, 20, 1, 0)
        self.g.close(8, 10, 20, 1, 0)
        self.assertEqual(self.g.phase, "closed")

    def test_one_one_two_reverse_accept(self):
        self.plan((1, 1, 2))
        for i, p in enumerate((A, B)):
            t = 10*i + 2
            self.g.arm(t, (p,), t+8)
            self.g.connected_probe(t+1, p)
            self.g.accept(t+3, event(p, i+1, t+2))
            self.g.begin_http(t+4, 10, 20, i+1, 0)
            self.g.finish_wave(t+5, 10, 20, i+1, 0)
        self.g.arm(22, (C, D), 40)
        self.g.accept(25, event(D, 3, 24))
        self.g.connected_probe(26, C)
        self.g.accept(27, event(C, 4, 26))
        self.g.connected_probe(28, D)
        pairs = self.g.begin_http(29, 10, 20, 4, 0)
        self.assertEqual(pairs, ((102, 204, 26), (103, 203, 24)))
        self.g.finish_wave(30, 10, 20, 4, 0)
        self.g.close(31, 10, 20, 4, 0)

    def test_replacement_same_count(self):
        self.plan((2,))
        self.g.arm(2, (A, B), 30)
        self.g.connected_probe(3, B)
        self.g.connected_probe(4, A)
        self.g.accept(6, event(B))
        self.rejected(self.g.accept, 7, event(C, 2, 6))

    def test_same_port_wrong_source(self):
        self.g.arm(2, (A,), 30)
        self.rejected(self.g.accept, 5, replace(event(A), flow=replace(A.flow, source=8)))

    def test_extra_while_running(self):
        self.ready()
        self.g.begin_http(6, 10, 20, 1, 0)
        self.rejected(self.g.accept, 8, event(B, 2, 7))

    def test_before_arm(self):
        self.rejected(self.g.accept, 5, event(A))

    def test_delayed_prior_accept(self):
        self.g.arm(6, (A,), 30)
        self.rejected(self.g.accept, 7, event(A))

    def test_missing_first(self):
        self.plan((2,))
        self.g.arm(2, (A, B), 30)
        self.rejected(self.g.accept, 6, event(B, 2))

    def test_missing_last(self):
        self.ready()
        self.rejected(self.g.begin_http, 6, 10, 20, 2, 0)

    def test_loss_at_completion(self):
        self.ready()
        self.g.begin_http(6, 10, 20, 1, 0)
        self.rejected(self.g.finish_wave, 7, 10, 20, 1, 1)

    def test_counter_without_binding(self):
        self.g.arm(2, (A,), 30)
        self.g.connected_probe(3, A)
        self.rejected(self.g.accept, 5, replace(event(A), server_cookie=None))

    def test_missing_client(self):
        self.g.arm(2, (A,), 30)
        self.g.accept(5, event(A))
        self.rejected(self.g.begin_http, 6, 10, 20, 1, 0)

    def test_cancel_between_accepts(self):
        self.plan((2,))
        self.g.arm(2, (A, B), 30)
        self.g.accept(5, event(A))
        self.rejected(self.g.revoke)
        with self.assertRaises(Revoked):
            self.g.accept(7, event(B, 2, 6))

    def test_deadline_while_waiting(self):
        self.g.arm(2, (A,), 30)
        self.rejected(self.g.check, 30, 10, 20, 0, 0)

    def test_restarted_listener(self):
        self.g.arm(2, (A,), 30)
        self.rejected(self.g.accept, 5, replace(event(A), generation=11))

    def test_restarted_client(self):
        self.ready()
        self.rejected(self.g.begin_http, 6, 10, 21, 1, 0)

    def test_reused_client_binding(self):
        self.g.arm(2, (A,), 30)
        self.rejected(self.g.connected_probe, 3, replace(A, client_cookie=555))

    def test_duplicated_accept(self):
        self.plan((2,))
        self.g.arm(2, (A, B), 30)
        self.g.accept(5, event(A))
        self.rejected(self.g.accept, 7, event(A, 2, 6))

    def test_same_server_cookie_on_two_flows(self):
        self.plan((2,))
        self.g.arm(2, (A, B), 30)
        self.g.accept(5, event(A))
        self.rejected(self.g.accept, 7, replace(event(B, 2, 6), server_cookie=201))

    def test_duplicate_client(self):
        self.plan((2,))
        self.rejected(self.g.arm, 2, (A, A), 30)

    def test_time_reversal(self):
        self.ready()
        self.rejected(self.g.begin_http, 4, 10, 20, 1, 0)

    def test_missing_tail_after_wave(self):
        self.ready()
        self.g.begin_http(6, 10, 20, 1, 0)
        self.g.finish_wave(7, 10, 20, 1, 0)
        self.rejected(self.g.close, 8, 10, 20, 2, 0)


    def test_event_behind_completed_boundary(self):
        self.g.arm(2, (A,), 30)
        self.g.check(7, 10, 20, 0, 0)
        self.rejected(self.g.accept, 9, event(A, 1, 6))

    def test_event_on_ambiguous_boundary(self):
        self.g.arm(2, (A,), 30)
        self.g.check(7, 10, 20, 0, 0)
        self.rejected(self.g.accept, 9, event(A, 1, 7))

    def test_cookie_collision_between_ends(self):
        self.g.arm(2, (A,), 30)
        self.rejected(self.g.accept, 5, replace(event(A), server_cookie=A.client_cookie))

    def test_incomplete_plan(self):
        self.plan((1, 1, 2))
        self.ready()
        self.g.begin_http(6, 10, 20, 1, 0)
        self.g.finish_wave(7, 10, 20, 1, 0)
        self.rejected(self.g.close, 8, 10, 20, 1, 0)

    def test_cookie_recycled_from_server(self):
        self.plan((1, 1, 2))
        self.ready()
        self.g.begin_http(6, 10, 20, 1, 0)
        self.g.finish_wave(7, 10, 20, 1, 0)
        self.rejected(self.g.arm, 8, (replace(B, client_cookie=201),), 20)


if __name__ == "__main__":
    unittest.main()
