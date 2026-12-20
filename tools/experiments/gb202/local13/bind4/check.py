"""CPU exercises. Run with python3 -IBS check.py. All identities are synthetic."""
from dataclasses import replace
from pathlib import Path
import runpy
import tempfile
import unittest

api = runpy.run_path(str(Path(__file__).with_name("trial.py")))
Trial, Request, Sample, Release, MS = (api[k] for k in ("Trial","Request","Sample","Release","MS"))


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"exercise.sqlite"
        self.t = Trial(self.path, "offline-1", "bound", 17)
        self.pair = "offline-1"
        self.start = Sample(100*MS, 800*MS, "bound", 17)
        self.t.fixture(self.pair, self.start)
        self.q = Request(self.pair, "T", self.start, "test-one")

    def snapshot(self, ms, **kwargs):
        now = replace(self.start, boot_ns=self.start.boot_ns+ms*MS,
                      outside_ns=self.start.outside_ns+ms*MS)
        return replace(now, **kwargs)

    def act(self, kind, ms, proof=None, **kw):
        return self.t.change(self.q, lambda: self.snapshot(ms, **kw), kind, proof)

    def denied(self, action, ms, **kw):
        with self.assertRaises(ValueError):
            self.act(action, ms, **kw)
        self.assertIn(self.t.inspect()[0], ("REVOKED", "CLOSED"))

    def step_t(self):
        self.act("request", 0)
        self.act("spend", 1)
        a = self.act("edge", 2)
        self.act("witness", 2, a)
        return a

    def proof(self, attempt, ms=6000):
        s = self.snapshot(ms)
        return Release(attempt, s.boot_ns-MS, s.boot_ns, s.outside_ns, True, True)

    def c_request(self, received=6010, at=6030):
        a = self.step_t()
        self.act("finish", received, self.proof(a))
        self.q = Request(self.pair, "C", self.snapshot(at), "test-two")

    def test_foreign_instance(self):
        with self.assertRaises(ValueError):
            Trial(self.path, "offline-other", "bound", 17).inspect()
        with self.assertRaises(ValueError):
            Trial(self.path, "offline-1", "bound", 18).inspect()
        with self.assertRaises(ValueError):
            Trial(self.path, "offline-1", "old", 17).inspect()

    def test_changed_at_fixture(self):
        with self.assertRaises(ValueError):
            self.t.fixture(self.pair, replace(self.start, binding="different"))

    def test_pause_between_external_commits(self):
        self.act("request", 0)
        self.act("spend", 1)
        a = self.act("edge", 2)
        self.denied("witness", 12, proof=a, outside_ns=self.start.outside_ns+412*MS)

    def test_withdraw_after_edge(self):
        self.act("request", 0)
        self.act("spend", 1)
        a = self.act("edge", 2)
        self.denied("revoke", 2)
        self.denied("witness", 3, proof=a)

    def test_pair(self):
        self.c_request()
        self.act("request", 6030)
        self.act("spend", 6040)
        a = self.act("edge", 6050)
        self.act("witness", 6050, a)
        self.act("finish", 12000, self.proof(a, 11999))
        self.assertEqual(self.t.inspect(), ("CLOSED", ("T","C")))
        self.denied("request", 12001)

    def test_old_binding(self):
        self.denied("request", 0, binding="archived")

    def test_wrong_issuer(self):
        self.q = replace(self.q, pair="offline-elsewhere")
        self.denied("request", 0)

    def test_duplicate(self):
        self.act("request", 0)
        self.act("spend", 1)
        self.denied("spend", 2)
        self.assertEqual(self.t.inspect()[1], ("T",))

    def test_ambiguous_after_commit(self):
        self.act("request", 0)
        self.act("spend", 1)
        self.t = Trial(self.path, "offline-1", "bound", 17)
        self.denied("edge", 2)
        self.assertEqual(self.t.inspect()[1], ("T",))

    def test_lost_reply(self):
        self.step_t()
        self.t = Trial(self.path, "offline-1", "bound", 17)
        self.denied("edge", 3)

    def test_c_without_clear(self):
        self.step_t()
        self.q = Request(self.pair, "C", self.snapshot(200), "test-two")
        self.denied("request", 200)

    def test_cross_stage_nonce(self):
        self.c_request()
        self.q = replace(self.q, nonce="test-one")
        self.denied("request", 6030)

    def test_new_generation(self):
        self.act("request", 0)
        self.denied("spend", 1, epoch=18)

    def test_late_reply(self):
        self.act("request", 249)
        self.denied("spend", 250)

    def test_late_after_commit(self):
        self.act("request", 0)
        self.act("spend", 249)
        self.denied("edge", 250)
        self.assertEqual(self.t.inspect()[1], ("T",))

    def test_external_only_expiry(self):
        self.act("request", 0)
        self.denied("spend", 10, outside_ns=self.start.outside_ns+410*MS)

    def test_boot_only_expiry(self):
        self.act("request", 0)
        self.denied("spend", 10, boot_ns=self.start.boot_ns+410*MS)

    def test_pause(self):
        self.act("request", 0)
        self.denied("spend", 1, continuous=False)

    def test_revocation(self):
        self.act("request", 0)
        self.act("spend", 1)
        self.denied("revoke", 1)
        self.denied("edge", 2)

    def test_lost_observation(self):
        self.act("request", 0)
        self.denied("spend", 1, observed=False)

    def test_demand(self):
        self.act("request", 0)
        self.act("spend", 1)
        self.denied("edge", 2, demand=True)

    def test_no_return(self):
        self.denied("request", 0, reversible=False)

    def test_vram(self):
        self.denied("request", 0, hardware_ok=False)

    def test_refuse_predated_release(self):
        a = self.step_t()
        self.denied("finish", 20, proof=self.proof(a, 2))

    def test_no_release(self):
        a = self.step_t()
        self.denied("finish", 6010, proof=replace(self.proof(a), context_gone=False))

    def test_stale_witness(self):
        self.step_t()
        self.denied("finish", 6010, proof=self.proof("obsolete"))

    def test_delay_in_delivery(self):
        self.c_request(received=7000, at=10990)
        self.act("request", 10990)
        self.act("spend", 10999)
        self.denied("edge", 11000)

    def test_incomplete_finish(self):
        self.step_t()
        self.denied("finish", 6001)

    def test_c_request_at_limit(self):
        self.c_request(received=7000, at=11000)
        self.denied("request", 11000)

    def test_rollback_of_guest(self):
        self.step_t()
        self.t = Trial(self.path, "offline-1", "bound", 17)
        self.denied("request", 0)

    def test_late_start(self):
        self.q = replace(self.q, sample=self.snapshot(29999))
        self.act("request", 29999)
        self.denied("spend", 30000)

    def test_cannot_reset_database(self):
        with self.assertRaises(FileExistsError):
            self.t.fixture(self.pair, self.start)

    def test_waiting_for_external_commit(self):
        import sqlite3
        import threading
        from concurrent.futures import ThreadPoolExecutor
        self.act("request", 0)
        entered = threading.Event()
        allowed = threading.Event()
        def spend():
            def observe():
                return self.snapshot(300 if allowed.is_set() else 1)
            entered.set()
            return self.t.change(self.q, observe, "spend")
        with ThreadPoolExecutor(1) as pool, sqlite3.connect(self.path) as lock:
            lock.execute("BEGIN IMMEDIATE")
            pending = pool.submit(spend)
            self.assertTrue(entered.wait(2))
            allowed.set()
            lock.commit()
            with self.assertRaises(ValueError):
                pending.result(timeout=3)
        self.assertEqual(self.t.inspect(), ("REVOKED", ()))

    def test_late_exit(self):
        a = self.step_t()
        self.denied("finish", 7502, proof=self.proof(a, 7501))


if __name__ == "__main__":
    unittest.main()
