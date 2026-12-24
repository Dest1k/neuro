"""Synthetic read3 only. No site code, sockets, clocks or subprocesses."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from concurrent.futures import ThreadPoolExecutor

from window_budget import ARCHIVE
from phases import Phases, LIMIT_NS, validate_open, recovery_observation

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
        self.p = Phases(PID, GEN, self.f, window=ARCHIVE)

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

    def busy_cutoff(self):
        self.r.update(admitted=5, active=1)
        self.assertEqual(self.close(), "draining")
        return lambda: self.f.at

    def test_pending_read(self):
        clock = self.busy_cutoff()
        before = self.p.last, self.p.samples, self.p.end
        self.f.fail = True
        self.assertEqual(self.p.step(drain_clock=clock), "draining")
        self.assertEqual((self.p.last, self.p.samples, self.p.end), before)
        self.assertEqual(self.p.drain_timeouts, 1)
        self.f.fail = False
        self.complete()
        self.f.gap = 70_000_000
        self.assertEqual(self.p.step(drain_clock=clock), "draining")
        self.f.gap = 1_000_000
        self.assertEqual(self.p.step(drain_clock=clock), "idle")
        self.assertEqual(self.p.max_gap_ns, self.p.max_drain_gap_ns)
        self.assertLess(self.p.max_strict_gap_ns, LIMIT_NS)
        self.f.gap = LIMIT_NS
        with self.assertRaises(ValueError):
            self.p.step()
        self.assertEqual(self.p.phase, "failed")

    def test_drain_keeps_identity_and_accounting(self):
        for change in (dict(revision=5), dict(interval=[LEASE[0], LEASE[1] - 1]),
                       dict(active=0, unknown=1), dict(active=2, admitted=6),
                       dict(generation="b" * 32)):
            with self.subTest(change=change):
                self.setUp()
                clock = self.busy_cutoff()
                self.f.gap = 60_000_000
                self.r.update(change)
                with self.assertRaises(ValueError):
                    self.p.step(drain_clock=clock)
                self.assertEqual(self.p.phase, "failed")

    def test_drain_expiry(self):
        self.busy_cutoff()
        self.f.fail = True
        clock = iter([LEASE[0] + 1, LEASE[0] + 55_000_000_000])
        with self.assertRaises(TimeoutError):
            self.p.step(drain_clock=lambda: next(clock))
        self.assertEqual(self.p.phase, "failed")

    def test_drain_never_authorizes_body(self):
        clock = self.busy_cutoff()
        with self.assertRaises(ValueError):
            self.p.step("body", True, drain_clock=clock)

    def test_timing_after_headers(self):
        self.start()
        self.f.fail = True
        with self.assertRaises(TimeoutError):
            self.p.step()
        self.assertEqual(self.p.phase, "failed")

    def test_recovery_read(self):
        t = [1]
        def clock():
            return t[0]

        def read():
            t[0] += LIMIT_NS
            if t[0] < 2 * LIMIT_NS:
                raise TimeoutError
            return {"at": t[0]}, t[0] - 1, t[0]

        self.assertEqual(recovery_observation(read, clock, lambda dt: None, 3 * LIMIT_NS)[2],
                         2 * LIMIT_NS + 1)
        with self.assertRaises(TimeoutError):
            recovery_observation(read, clock, lambda dt: None, t[0] + LIMIT_NS)
        with self.assertRaises(ValueError):
            recovery_observation(lambda: ({"at": 3}, 1, LIMIT_NS + 1), clock,
                                 lambda dt: None, 10 * LIMIT_NS)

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
            Phases(PID, GEN, self.f, window=ARCHIVE, before=before)
        rec = (PID, GEN, before[0]["at"], 2)
        self.p = Phases(PID, GEN, self.f, window=ARCHIVE, before=before, reconciled=rec)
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


class TestFloor(unittest.TestCase):
    def setUp(self):
        self.f = Feed()
        self.r = self.f.row
        self.floor = dict(at=100_000, open=True, revision=17, admitted=6, completed=3,
                          active=1, pending=1, refused=1, unknown=2)
        self.rec = (PID, GEN, self.floor["at"], 2)
        self.r.update(admitted=8, completed=4, active=2, pending=1, refused=3,
                      revision=17, unknown=2)

    def bind(self):
        return Phases.from_floor(PID, GEN, self.f, window=ARCHIVE, floor=self.floor, reconciled=self.rec)

    def through_body(self):
        p = self.bind()
        self.assertEqual(self.f.reads, 1)
        self.r.update(interval=list(LEASE), revision=self.floor["revision"] + 1)
        self.assertEqual(p.step(lease=LEASE), "draining")
        self.r.update(active=0, completed=6)
        self.assertEqual(p.step(), "draining")
        self.r.update(pending=0)
        self.assertEqual(p.step(), "idle")
        self.assertEqual(p.step("headers"), "headers")
        self.r.update(admitted=9, active=1)
        self.assertEqual(p.step("body", True), "body")
        return p

    def settled(self):
        p = self.through_body()
        self.assertEqual(p.step("delivered", OK), "finishing")
        self.r.update(active=0, completed=7)
        self.assertEqual(p.step(), "delivered")
        self.assertEqual(p.step("settled", True), "settled")
        return p

    def test_history_public_drain_delivery_and_reopen(self):
        for revision in (0, 17, 100019):
            with self.subTest(revision=revision):
                self.setUp()
                self.floor["revision"] = self.r["revision"] = revision
                p = self.settled()
                self.assertEqual(p.last["revision"], revision + 1)
                self.r.update(interval=None, revision=revision + 2, active=2, admitted=11)
                self.assertEqual(p.step("opened"), "opened")
                self.assertEqual(p.last["unknown"], 2)
                self.assertEqual(self.f.reads, p.samples)

    def test_confirmation_identity_and_types(self):
        for proof in (None, True, list(self.rec), self.rec[:-1], (PID+1, GEN, 100_000, 2),
                      (PID, "b"*32, 100_000, 2), (PID, GEN, 1_000_000, 2),
                      (PID, GEN, 100_000, 1), (PID, GEN, 100_000, 2.0)):
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                Phases.from_floor(PID, GEN, self.f, window=ARCHIVE, floor=self.floor, reconciled=proof)

    def test_pinned_floor_integrity(self):
        for change in (dict(open=False), dict(open=1), dict(interval=list(LEASE)),
                       dict(pid=43), dict(generation="b"*32), dict(unknown=True),
                       dict(active=0), dict(pending=-1), dict(revision=16), dict(refused=4),
                       dict(admitted=9, completed=6), dict(admitted=7, completed=5),
                       dict(unknown=0, admitted=4), dict(revision=17.0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Phases.from_floor(PID, GEN, self.f, window=ARCHIVE, floor=self.floor | change, reconciled=self.rec)

    def test_fresh_open_required(self):
        row, begin, end = self.f(PID, GEN)
        def verify(change, lo=begin, hi=end):
            return validate_open(row | change, lo, hi, PID, GEN, floor=self.floor,
                                 reconciled=self.rec)
        checked = verify({})
        self.assertEqual(checked, row)
        self.assertIsNot(checked, row)
        for change in (dict(unknown=3, admitted=9), dict(unknown=1, admitted=7),
                       dict(unknown=0, admitted=6), dict(interval=[1, 10**9]),
                       dict(generation="b"*32), dict(pid=43), dict(revision=18),
                       dict(refused=0), dict(completed=2, active=4)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(change)
        with self.assertRaises(ValueError):
            verify({}, lo=self.floor["at"])
        with self.assertRaises(ValueError):
            verify({}, hi=begin + LIMIT_NS)

    def test_zero_floor_cannot_absorb_new_unknown(self):
        floor = dict(self.floor, unknown=0, admitted=4)
        with self.assertRaises(ValueError):
            Phases.from_floor(PID, GEN, self.f, window=ARCHIVE, floor=floor)
        self.r.update(unknown=0, admitted=6)
        self.assertEqual(Phases.from_floor(PID, GEN, self.f, window=ARCHIVE, floor=floor).phase, "open")

    def test_reconciled_count_stays_fixed_in_all_phases(self):
        for stage in ("closure", "draining", "body", "opened"):
            for count in (1, 3):
                with self.subTest(stage=stage, count=count):
                    self.setUp()
                    event, options = None, {}
                    if stage in ("closure", "draining"):
                        p = self.bind()
                        self.r.update(interval=list(LEASE), revision=18)
                        if stage == "closure":
                            options = dict(lease=LEASE)
                        else:
                            self.assertEqual(p.step(lease=LEASE), "draining")
                    elif stage == "body":
                        p = self.through_body()
                    else:
                        p = self.settled()
                        self.r.update(interval=None, revision=19, admitted=11, active=2)
                        event = "opened"
                    self.r.update(unknown=count, active=self.r["active"] + 2 - count)
                    with self.assertRaises(ValueError):
                        p.step(event, **options)
                    self.assertEqual(p.phase, "failed")

    def test_proof_cannot_replace_delivery(self):
        p = self.through_body()
        self.r.update(active=0, completed=7)
        with self.assertRaises(ValueError):
            p.step("delivered", OK | dict(digest_match=False))
        self.assertEqual(p.phase, "failed")

    def test_no_headers_during_pending(self):
        p = self.bind()
        self.r.update(interval=list(LEASE), revision=18, completed=6, active=0)
        self.assertEqual(p.step(lease=LEASE), "draining")
        with self.assertRaises(ValueError):
            p.step("headers")
        self.assertEqual(p.phase, "failed")


if __name__ == "__main__":
    unittest.main()
