# SPDX-License-Identifier: MIT
"""Synthetic monotonic timelines only. No operator or hardware dependencies."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe359 import Engine, Gateway, Plan, Probe, Safety, Snapshot, Stream


MS = 1_000_000
NOW = 100 * MS
STOP = 105 * MS
ZERO = (0, 0, 0, 0)
RIDS = ("a", "b")
PLAN = Plan("trial", 1, "r43-run", RIDS, 1, MS, 500 * MS, 5 * MS,
            ttft_ns=55 * MS, gap_ns=20 * MS, response_ns=150 * MS)
SAMPLE = Snapshot(
    Gateway(99 * MS, 113 * MS, 1, RIDS, True, True),
    Engine(98 * MS, 111 * MS, "r43-run", running=2, waiting=0, ctx_requests=0,
           ctx_tokens=0, generation_requests=2, generation_tokens=8, is_dummy=False,
           kv_permille=820, pressure_clear=True),
    Safety(NOW, 122 * MS, "trial", True, True, STOP),
    tuple(Stream(97 * MS, 112 * MS, rid, 10 * MS, 20 * MS, 65 * MS,
                 95 * MS, 15 * MS, 120 * MS, True) for rid in RIDS))


def change(source, **values):
    if type(source) is int:
        rows = list(SAMPLE.streams)
        rows[source] = replace(rows[source], **values)
        return replace(SAMPLE, streams=tuple(rows))
    return replace(SAMPLE, **{source: replace(getattr(SAMPLE, source), **values)})


class ProbeTests(unittest.TestCase):
    def held(self, sample, now=NOW, plan=PLAN):
        trial = Probe(plan)
        result = trial.decide(now, sample)
        self.assertEqual((result.duty, result.until_ns), (ZERO, 0))
        self.assertEqual(trial.decide(NOW, SAMPLE).reason, "spent")

    def test_exact_cap_then_zero_even_on_fresh_observation(self):
        for width, expected in ((1, (1, 0, 0, 0)), (2, (1, 1, 0, 0)), (4, (1, 1, 1, 1))):
            trial = Probe(replace(PLAN, width=width))
            result = trial.decide(NOW, SAMPLE)
            self.assertEqual((result.duty, result.until_ns), (expected, STOP))
            self.assertEqual(trial.decide(NOW + 1, SAMPLE).duty, ZERO)
            self.assertEqual(trial.revoke().duty, ZERO)

    def test_single_stream_does_not_change_gpu_width(self):
        ids = ("b",)
        plan = replace(PLAN, rids=ids, width=4)
        row = replace(SAMPLE.streams[1], request_ns=45 * MS, body_sent_ns=55 * MS,
                      first_text_ns=95 * MS, worst_gap_ns=0)
        sample = replace(SAMPLE, gateway=replace(SAMPLE.gateway, rids=ids),
                         engine=replace(SAMPLE.engine, running=1, generation_requests=1),
                         streams=(row,))
        self.assertEqual(Probe(plan).decide(NOW, sample).duty, (1, 1, 1, 1))

    def test_bad_plan(self):
        for field, values in dict(width=(True, 0, 3, 5, 1.0), revision=(0, True),
                                  rids=((), ("a", "a"), ("",), ["a"]),
                                  max_pulse_ns=(0, 350 * MS, 500 * MS),
                                  begin_ns=(PLAN.end_ns,), gap_ns=(0,)).items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    replace(PLAN, **{field: value})

    def test_revocation_is_terminal(self):
        for granted in (True, False):
            trial = Probe(PLAN)
            if granted:
                self.assertEqual(trial.decide(NOW, SAMPLE).duty[0], 1)
            self.assertEqual(trial.revoke().duty, ZERO)
            self.assertEqual(trial.decide(NOW, SAMPLE).duty, ZERO)

    def test_concurrent_duplicate(self):
        trial = Probe(PLAN)
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: trial.decide(NOW, SAMPLE), range(32)))
        self.assertEqual(sum(sum(row.duty) for row in results), 1)

    def test_independent_expiry_future_or_pre_window(self):
        for source in ("gateway", "engine", "safety", 0, 1):
            for values in (dict(at_ns=NOW + 1), dict(at_ns=MS - 1),
                           dict(expires_ns=STOP), dict(expires_ns=NOW), dict(expires_ns=None)):
                with self.subTest(source=source, values=values):
                    self.held(change(source, **values))
        for source in ("gateway", "engine"):
            self.held(change(source, at_ns=65 * MS))
        self.held(SAMPLE, plan=replace(PLAN, end_ns=STOP))
        self.held(SAMPLE, now=True)
        self.held(None)
        self.held(replace(SAMPLE, streams=SAMPLE.streams[:1]))

    def test_control_loss_and_unbounded_frame(self):
        for bound in (None, True, NOW, STOP + 1, NOW + 350 * MS):
            self.held(change("safety", stop_by_ns=bound))
        for values in (dict(hold_acked=False), dict(operation="other"), dict(protections_ok=1)):
            self.held(change("safety", **values))

    def test_new_demand_same_size_substitution_and_engine_anomalies(self):
        for values in (dict(revision=2), dict(revision=True), dict(isolated=False),
                       dict(demand_clear=False), dict(rids=("c", "b"))):
            self.held(change("gateway", **values))
        for values in (dict(running=3), dict(running=1), dict(waiting=1), dict(waiting=False),
                       dict(ctx_tokens=3), dict(generation_tokens=0), dict(kv_permille=950),
                       dict(is_dummy=True), dict(ctx_requests=1), dict(generation_requests=1),
                       dict(kv_permille=None), dict(pressure_clear=False), dict(generation="new")):
            self.held(change("engine", **values))

    def test_each_stream_needs_confirmed_body_live_content_and_group_quality(self):
        for i in range(2):
            for values in (dict(rid=RIDS[1-i]), dict(active=False), dict(body_sent_ns=None),
                           dict(body_sent_ns=66 * MS), dict(first_text_ns=None),
                           dict(first_text_ns=65 * MS + 1), dict(worst_gap_ns=20 * MS),
                           dict(worst_gap_ns=0), dict(last_text_ns=85 * MS),
                           dict(last_text_ns=98 * MS), dict(progress_by_ns=STOP)):
                with self.subTest(stream=i, values=values):
                    self.held(change(i, **values))
        self.held(SAMPLE, plan=replace(PLAN, response_ns=STOP - 10 * MS))


if __name__ == "__main__":
    unittest.main()
