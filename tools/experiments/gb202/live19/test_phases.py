"""Synthetic read3 only. No site code, sockets, clocks or subprocesses."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from concurrent.futures import ThreadPoolExecutor

from phases import Phases, LIMIT_NS

PID, GEN = 42, "a" * 32
LEASE = (1_500_000, 110_000_000_000)
OK = dict(ok=True, digest_match=True, error_free=True, http_status=200,
          prompt_tokens=371, completion_tokens=64, body_ns=1, headers_ns=2,
          content_first_ns=3, done_ns=4, eof_ns=5, finish_ns=6)


class Feed:
    def __init__(self):
        self.row = dict(pid=PID, generation=GEN, interval=None, revision=2,
                        admitted=4, completed=4, active=0, refused=1, unknown=0, pending=0)
        self.at = self.reads = 0
        self.gap = 1_000_000
        self.duration = 100
        self.fail = False

    def __call__(self, pid, generation):
        if (pid, generation) != (PID, GEN):
            raise AssertionError("wrong identity")
        self.reads += 1
        if self.fail:
            raise TimeoutError
        self.at += self.gap
        return dict(self.row, at=self.at), self.at - 1, self.at - 1 + self.duration


class TestPhases(unittest.TestCase):
    def setUp(self):
        self.f = Feed()
        self.r = self.f.row
        self.p = Phases(PID, GEN, self.f)

    def close(self):
        self.r.update(interval=list(LEASE), revision=3)
        return self.p.step(lease=LEASE)

    def start(self):
        self.assertEqual(self.close(), "idle")
        self.assertEqual(self.p.step("headers"), "headers")
        self.r.update(admitted=5, active=1)
        self.assertEqual(self.p.step("body", True), "body")

    def complete(self):
        self.r.update(completed=5, active=0)

    def settle(self):
        self.start()
        self.complete()
        self.assertEqual(self.p.step("delivered", OK), "delivered")
        self.assertEqual(self.p.step("settled", True), "settled")

    def reject(self, *args, **kwargs):
        with self.assertRaises((ValueError, TimeoutError)):
            self.p.step(*args, **kwargs)
        self.assertEqual(self.p.phase, "failed")
        reads = self.f.reads
        with self.assertRaises(ValueError):
            self.p.step()
        self.assertEqual(self.f.reads, reads)

    def test_server_first_and_new_public_work_on_open(self):
        self.start()
        self.complete()
        self.assertEqual(self.p.step(), "body")
        self.r.update(refused=94)
        self.assertEqual(self.p.step("delivered", OK), "delivered")
        self.assertEqual(self.p.step(), "delivered")
        self.assertEqual(self.p.step("settled", True), "settled")
        self.r.update(interval=None, revision=4, admitted=7, completed=6, active=1)
        self.assertEqual(self.p.step("opened"), "opened")
        self.assertEqual(self.p.max_gap_ns, self.f.gap)
        self.assertEqual(self.p.max_read_ns, self.f.duration)
        self.assertEqual(self.f.reads, self.p.samples)
        with self.assertRaises(ValueError):
            self.p.step("opened")

    def test_client_first_one_delivery_proof(self):
        self.start()
        payload = dict(OK)
        self.assertEqual(self.p.step("delivered", payload), "finishing")
        payload.clear()
        self.assertEqual(self.p.step(), "finishing")
        self.complete()
        self.assertEqual(self.p.step(), "delivered")
        self.assertEqual(self.p.step("settled", True), "settled")

    def test_drain_includes_pre_cut_race(self):
        self.r.update(admitted=7, active=3)
        self.assertEqual(self.close(), "draining")
        self.r.update(completed=7, active=0, pending=1)
        self.assertEqual(self.p.step(), "draining")
        self.r.update(pending=0)
        self.assertEqual(self.p.step(), "idle")
        self.p.step("headers")
        self.p.step()
        self.r.update(admitted=8, active=1)
        self.assertEqual(self.p.step(), "headers")
        self.assertEqual(self.p.step("body", True), "body")
        self.r.update(completed=8, active=0)
        self.assertEqual(self.p.step("delivered", OK), "delivered")

    def test_unknown_reconciliation(self):
        self.f = Feed()
        self.r = self.f.row
        self.r.update(admitted=6, unknown=2)
        before = self.f(PID, GEN)
        with self.assertRaises(ValueError):
            Phases(PID, GEN, self.f, before=before)
        rec = (PID, GEN, before[0]["at"], 2)
        self.p = Phases(PID, GEN, self.f, before=before, reconciled=rec)
        self.assertEqual(self.close(), "idle")
        self.r.update(admitted=7, unknown=3)
        self.reject()

    def test_duplicate_delivery(self):
        self.start()
        self.p.step("delivered", OK)
        self.reject("delivered", OK)

    def test_no_hold(self):
        self.close()
        self.p.step("headers")
        self.r.update(admitted=5, active=1)
        self.reject("body", False)

    def test_lost_control_before_body(self):
        self.close()
        self.p.step("headers")
        self.r.update(admitted=5, completed=5)
        self.reject()

    def test_no_headers_during_drain(self):
        self.r.update(admitted=5, active=1)
        self.close()
        self.reject("headers")

    def test_no_second_admission_during_drain(self):
        self.r.update(admitted=5, active=1)
        self.close()
        self.r.update(admitted=6, completed=6, active=0)
        self.reject()

    def test_no_implicit_delivery(self):
        self.start()
        self.complete()
        self.reject("settled", True)

    def test_corrupt_delivery_before_gateway_finish(self):
        self.start()
        self.reject("delivered", OK | dict(eof_ns=4))

    def test_bad_open(self):
        for change in (dict(revision=5), dict(interval=list(LEASE)), dict(generation="b"*32),
                       dict(pid=43), dict(pending=1), dict(refused=0),
                       dict(unknown=1, admitted=6), dict(admitted=4, completed=4)):
            with self.subTest(change=change):
                self.setUp()
                self.settle()
                self.r.update(interval=None, revision=4)
                self.r.update(change)
                self.reject("opened")

    def test_control_integrity(self):
        for change in (dict(unknown=1, active=0), dict(admitted=6, active=2), dict(pending=1),
                       dict(interval=None), dict(revision=4), dict(completed=True), dict(refused=0),
                       dict(attempt=1), dict(interval=[LEASE[0], LEASE[1] + 1])):
            with self.subTest(change=change):
                self.setUp()
                self.start()
                self.r.update(change)
                self.reject()

    def test_interval_and_read_strictness(self):
        self.start()
        self.f.gap = LIMIT_NS - 1
        self.p.step()
        self.f.gap = LIMIT_NS
        self.reject()
        self.setUp()
        self.f.duration = LIMIT_NS
        self.r.update(interval=list(LEASE), revision=3)
        self.reject(lease=LEASE)

    def test_no_retry_after_read_failure(self):
        self.start()
        self.f.fail = True
        self.reject()

    def test_no_overlap(self):
        self.start()
        self.f.gap = self.f.duration
        self.reject()

    def test_external_mutation_and_parallel_samples(self):
        self.start()
        copy = self.p.last
        copy["interval"][0] += 1
        self.assertEqual(self.p.last["interval"], list(LEASE))
        with ThreadPoolExecutor(max_workers=4) as threads:
            results = list(threads.map(lambda _: self.p.step(), range(120)))
        self.assertEqual(results, ["body"] * 120)
        self.assertEqual(self.p.samples, self.f.reads)


if __name__ == "__main__":
    unittest.main()
