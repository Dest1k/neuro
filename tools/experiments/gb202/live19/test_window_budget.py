"""Synthetic BOOTTIME and read3 traces. No operations, timers or hardware."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from phases import Phases, LIMIT_NS
from test_phases import Feed, PID, GEN
from timer_horizon import diagnosis, conflicts, PREPARATION_US
from window_budget import ARCHIVE, WindowPlan


S = 10**9
START = 1_500_000
FIRST = WindowPlan(operation="trial", generation=3, start_ns=START,
                   deadline_ns=START+600*S, reserve_ns=80*S, drain_ns=95*S,
                   lease_end_ns=START+540*S)
LONG = replace(FIRST, deadline_ns=START+1200*S, lease_end_ns=START+1100*S,
               drain_ns=156*S)


def timer(due, stamp, **change):
    return dict(operation="trial", generation=3, requested_due_ns=due,
                timer_due_ns=due, confirmed_ns=stamp, independent=True) | change


class Budget(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()
        self.proof = timer(START + 520*S, START-1)
        self.armed = FIRST.arm(**self.proof)

    def close(self, *, active=True, plan=None):
        trace = Phases(PID, GEN, self.feed, window=self.armed, cohort_plan=plan)
        self.feed.row.update(interval=list(FIRST.lease), revision=3,
                             active=int(active), admitted=4+int(active))
        trace.step(lease=FIRST.lease)
        return trace

    def change(self, trace, *, plan=LONG, clock=None, **bad):
        self.feed.row.update(interval=list(plan.lease), revision=4)
        args = timer(START+1080*S, trace.end+1, **bad)
        return trace.extend(plan, **args, clock=clock or (lambda: self.feed.at + 500))

    def test_explicit_bounds_and_legacy_ceiling(self):
        with self.assertRaises(TypeError):
            Phases(PID, GEN, self.feed)
        with self.assertRaises(ValueError):
            Phases(PID, GEN, self.feed, window=None)
        old = Phases(PID, GEN, self.feed, window=ARCHIVE)
        self.feed.row.update(interval=list(FIRST.lease), revision=3)
        with self.assertRaises(ValueError):
            old.step(lease=FIRST.lease)

    def test_invalid_budget(self):
        for bad in [dict(operation=""), dict(generation=False), dict(start_ns=0),
                    dict(reserve_ns=0), dict(reserve_ns=True), dict(drain_ns=-1),
                    dict(lease_end_ns=10**19, deadline_ns=10**19+S),
                    dict(deadline_ns=FIRST.start_ns+FIRST.drain_ns+FIRST.reserve_ns)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replace(FIRST, **bad)

    def test_unconfirmed_foreign_or_exhausted(self):
        late = self.armed.timer_due_ns+1
        for bad in [dict(independent=1), dict(independent=False), dict(operation="other"),
                    dict(generation=True), dict(generation=4), dict(confirmed_ns=START),
                    dict(requested_due_ns=late), dict(timer_due_ns=late, requested_due_ns=late)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                FIRST.arm(**(self.proof | bad))

    def test_calendar_includes_recovery_and_rounds_up_only_once(self):
        plan = replace(FIRST, deadline_ns=FIRST.deadline_ns+1)
        now = 15
        limit = now + PREPARATION_US + 610_000_001
        rows = [dict(unit=k+".timer", next=limit+i)
                for i, k in enumerate(("apt-daily", "fwupd-refresh"))]
        self.assertEqual(diagnosis(rows, now, plan=ARCHIVE), [])
        hit, = diagnosis(iter(rows), now, plan=plan, preparation_us=PREPARATION_US)
        self.assertEqual(hit["margin_us"], 0)
        self.assertEqual(len(diagnosis(rows, now, plan=LONG, preparation_us=PREPARATION_US)), 2)
        with self.assertRaises(TypeError):
            conflicts(rows, sampled_us=now, preparation_us=0)

    def test_bound_interval_must_match(self):
        trace = Phases(PID, GEN, self.feed, window=self.armed)
        shorter = START, START+105*S
        self.feed.row.update(interval=list(shorter), revision=3)
        with self.assertRaises(ValueError):
            trace.step(lease=shorter)

    def test_drain_past_legacy_limit_still_needs_two_fresh_reads(self):
        trace = self.close()
        self.feed.at += 60*S
        self.feed.row.update(active=0, completed=5)
        self.assertEqual(trace.step(drain_clock=lambda: self.feed.at), "draining")
        self.assertEqual(trace.step(drain_clock=lambda: self.feed.at), "idle")
        self.assertEqual(trace.step("headers"), "headers")

    def test_drain_cutoff_exactly_at_end(self):
        for passive in (False, True):
            self.setUp()
            trace = self.close()
            limit = START + FIRST.drain_ns
            self.feed.at = limit - self.feed.gap - self.feed.duration + 1
            with self.assertRaises(ValueError):
                trace.step(drain_clock=(lambda: self.feed.at) if passive else None)

    def test_multiple_changes_before_first_header(self):
        trace = self.close()
        first = self.change(trace)
        self.assertIs(first.previous, self.armed)
        self.assertEqual(trace.phase, "draining")
        self.feed.at += 100*S
        self.feed.row.update(active=0, completed=5)
        trace.step(drain_clock=lambda: self.feed.at)
        self.assertEqual(trace.step(drain_clock=lambda: self.feed.at), "idle")
        later = replace(LONG, lease_end_ns=START+1400*S, deadline_ns=START+1500*S)
        self.feed.row.update(interval=list(later.lease), revision=5)
        proof = timer(START+1380*S, trace.end+1)
        trace.extend(later, **proof, clock=lambda: self.feed.at+500)
        self.assertEqual(len(trace.extensions), 2)
        self.assertEqual(trace.isolated["revision"], 5)
        self.assertEqual(trace.step("headers"), "headers")
        with self.assertRaises(ValueError):
            self.change(trace)
        self.assertIs(trace.window.plan, later)
        self.assertEqual(trace.phase, "failed")

    def test_idle_extension_keeps_cohort(self):
        plan = [dict(rid=str(i)*32, body_sha256="b"*64, prompt_tokens=1,
                     completion_tokens=1, assignment_match=True, answer_correct=True)
                for i in [1, 2]]
        trace = self.close(active=False, plan=plan)
        self.change(trace)
        self.assertEqual(trace.step("headers"), "headers")
        self.feed.row.update(active=1, admitted=5)
        body = dict(rid=plan[0]["rid"], hold=True)
        self.assertEqual(trace.step("body", body), "body")

    def test_old_cutoff_survives_unknown_outcome_or_bad_binding(self):
        for bad in [dict(independent=False), dict(timer_due_ns=self.armed.timer_due_ns),
                    dict(generation=5), dict(operation="other"),
                    dict(plan=replace(LONG, operation="other"), operation="other"),
                    dict(plan=replace(LONG, generation=4), generation=4),
                    dict(plan=replace(LONG, start_ns=START+1)),
                    dict(plan=replace(LONG, reserve_ns=FIRST.reserve_ns-1)),
                    dict(plan=replace(LONG, lease_end_ns=FIRST.lease_end_ns)),
                    dict(confirmed_ns=START), dict(confirmed_ns=self.armed.timer_due_ns),
                    dict(clock=iter((2_000_500, 3_000_000+LIMIT_NS)).__next__),
                    dict(clock=iter((2_000_500, self.armed.timer_due_ns)).__next__)]:
            self.setUp()
            trace = self.close(active=False)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.change(trace, **bad)
            self.assertIs(trace.window, self.armed)
            self.assertEqual(trace.phase, "failed")
            self.assertEqual(trace.extensions, [])

    def test_bad_revision_lost_read_and_late_drain(self):
        for fault in ("revision", "gap", "read", "drain", "unobserved", "demand"):
            self.setUp()
            trace = self.close(active=fault != "demand")
            self.feed.row.update(interval=list(LONG.lease), revision=4)
            if fault == "revision":
                self.feed.row.update(revision=5)
            elif fault == "gap":
                self.feed.gap = LIMIT_NS
            elif fault == "read":
                self.feed.fail = True
            elif fault == "unobserved":
                self.feed.row.update(interval=list(FIRST.lease))
            elif fault == "demand":
                self.feed.row.update(pending=1)
            proof = timer(START+1080*S, trace.end+1)
            when = iter([trace.end+100, START+FIRST.drain_ns if fault=="drain" else trace.end+1_000_500])
            with self.subTest(fault=fault), self.assertRaises((ValueError, TimeoutError)):
                trace.extend(LONG, **proof, clock=lambda: next(when))
            self.assertEqual(trace.phase, "failed")
            self.assertIs(trace.window, self.armed)
            self.assertEqual(trace.last["revision"], 3)


if __name__ == "__main__":
    unittest.main()
