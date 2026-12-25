# SPDX-License-Identifier: MIT
"""Autonomous CPU tests for reader484 with a fake SnapshotReader-like object."""
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reader359
import reader484


SIGN_KEYS = {"prefill", "mixed", "decode", "dummy", "unknown"}
COUNTER_KEYS = {
    "packets", "is_dummy", "ctx_requests", "ctx_tokens",
    "generation_requests", "generation_tokens",
}


def details_packet(index=0, *, is_dummy=0, ctx_requests=0, ctx_tokens=0,
                   generation_requests=0, generation_tokens=0, source=None):
    if source is None:
        source = 100 + index
    stats = dict(
        running=0, waiting=0, skipped_waiting=0, kv_ppm=0,
        iteration_index=index, ctx_requests=ctx_requests,
        ctx_tokens=ctx_tokens, generation_requests=generation_requests,
        generation_tokens=generation_tokens, elapsed_ns=0,
        is_dummy=is_dummy,
    )
    return SimpleNamespace(
        source_time_ns=source, kind="details:no_timestamp", stats=stats
    )


def snapshot_packet(index=0, **extra):
    stats = dict(
        iteration_index=index, is_dummy=0, ctx_requests=0, ctx_tokens=0,
        generation_requests=1, generation_tokens=6, frontend_lag_ns=3,
    )
    stats.update(extra)
    return SimpleNamespace(
        source_time_ns=100 + index, kind="snapshot", stats=stats
    )


class Sequence:
    ttl_ns = 350_000_000

    def __init__(self, events):
        self.events = iter(events)
        self.now = 0

    def wait_readable(self, timeout):
        self.now += 1
        self.event = next(self.events, None)
        if self.event is None:
            self.now += int(timeout * 1e9)
            return False
        return True

    def read(self):
        if isinstance(self.event, str):
            return SimpleNamespace(error=self.event, observations=())
        return SimpleNamespace(error=None, observations=self.event)


def simulate(events, *, module=reader484, monotonic=10_000):
    reader = Sequence(events)
    with patch.object(module, "_boottime_ns", lambda: reader.now), \
            patch.object(time, "monotonic_ns", return_value=monotonic):
        return module._observe(reader, 100, 2_000_000_000)


def empty_summary():
    return {
        "signs": {name: 0 for name in
                  ("prefill", "mixed", "decode", "dummy", "unknown")},
        "counters": {
            "packets": 0, "is_dummy": 0, "ctx_requests": 0,
            "ctx_tokens": 0, "generation_requests": 0,
            "generation_tokens": 0,
        },
    }


class Reader484Tests(unittest.TestCase):
    def test_phase_signs_and_field_counters(self):
        events = [[
            details_packet(0, ctx_requests=1),
            details_packet(1, ctx_tokens=2),
            details_packet(2, ctx_requests=1, generation_tokens=1),
            details_packet(3, generation_requests=2, generation_tokens=12),
            details_packet(4, is_dummy=1, ctx_requests=1,
                           generation_requests=1, generation_tokens=1),
            details_packet(5),
            details_packet(6, generation_requests=1),
        ]]
        result = simulate(events)
        self.assertEqual(result["schema"], "reader484.v1")
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["outcome"], "deadline")
        self.assertEqual(result["phases"],
                         {"details:no_timestamp": 7})
        self.assertEqual(result["iteration_gaps"], 0)
        self.assertEqual(result["no_timestamp_summary"], {
            "signs": {
                "prefill": 2, "mixed": 1, "decode": 1,
                "dummy": 1, "unknown": 2,
            },
            "counters": {
                "packets": 7, "is_dummy": 1,
                "ctx_requests": 3, "ctx_tokens": 2,
                "generation_requests": 4, "generation_tokens": 14,
            },
        })

    def test_summary_is_bounded_and_has_no_time_or_extra_fields(self):
        events = [[details_packet(i, is_dummy=i % 2)]
                  for i in range(1100)]
        result = simulate(events)
        summary = result["no_timestamp_summary"]
        self.assertEqual(set(summary), {"signs", "counters"})
        self.assertEqual(set(summary["signs"]), SIGN_KEYS)
        self.assertEqual(set(summary["counters"]), COUNTER_KEYS)
        self.assertEqual(summary["signs"], {
            "prefill": 0, "mixed": 0, "decode": 0,
            "dummy": 550, "unknown": 550,
        })
        self.assertEqual(summary["counters"]["packets"], 1100)
        self.assertEqual(summary["counters"]["is_dummy"], 550)
        for mapping in summary.values():
            for value in mapping.values():
                self.assertIs(type(value), int)
        self.assertEqual(result["phases"],
                         {"details:no_timestamp": 1100})
        self.assertEqual(len(result["callback_runs"]), 1)

    def test_snapshots_do_not_enter_no_timestamp_summary(self):
        result = simulate([[
            snapshot_packet(0, ctx_requests=2),
            details_packet(1, ctx_requests=1),
        ]])
        self.assertEqual(result["phases"],
                         {"mixed": 1, "details:no_timestamp": 1})
        self.assertEqual(result["no_timestamp_summary"], {
            "signs": {
                "prefill": 1, "mixed": 0, "decode": 0,
                "dummy": 0, "unknown": 0,
            },
            "counters": {
                "packets": 1, "is_dummy": 0,
                "ctx_requests": 1, "ctx_tokens": 0,
                "generation_requests": 0, "generation_tokens": 0,
            },
        })

    def test_summary_does_not_depend_on_receive_time(self):
        events = [[
            details_packet(0, ctx_requests=1),
            details_packet(1, generation_requests=1, generation_tokens=6),
        ]]
        early = simulate(events, monotonic=10_000)
        late = simulate(events, monotonic=20_000)
        self.assertNotEqual(early["max_delivery_ns"],
                            late["max_delivery_ns"])
        self.assertEqual(early["no_timestamp_summary"],
                         late["no_timestamp_summary"])

    def test_detail_packet_still_faces_original_ttl(self):
        result = simulate(
            [[details_packet(0, ctx_requests=1)]], monotonic=400_000_000
        )
        self.assertEqual(result["outcome"], "stale")
        self.assertEqual(result["packets"], 0)
        self.assertEqual(result["no_timestamp_summary"], empty_summary())

    def test_silence_and_explicit_zero_signs(self):
        result = simulate([])
        self.assertEqual(result["packets"], 0)
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["no_timestamp_summary"], empty_summary())
        self.assertEqual(set(result["no_timestamp_summary"]["signs"]),
                         SIGN_KEYS)

    def test_terminal_failure_keeps_prior_summary(self):
        result = simulate([[
            details_packet(0, ctx_requests=1)
        ], "integrity", [details_packet(1, generation_requests=1)]])
        self.assertEqual(result["outcome"], "integrity")
        self.assertEqual(result["packets"], 1)
        self.assertEqual(result["no_timestamp_summary"]["signs"]["prefill"],
                         1)
        self.assertEqual(result["no_timestamp_summary"]["counters"]["packets"],
                         1)

    def test_original_fields_are_unchanged_from_reader359(self):
        events = [
            [snapshot_packet(1), snapshot_packet(2)],
            [details_packet(3, ctx_requests=1)],
            [snapshot_packet(4, generation_tokens=0)],
        ]
        old = simulate(events, module=reader359)
        new = simulate(events, module=reader484)
        self.assertEqual(old["schema"], "reader359.v1")
        self.assertEqual(new["schema"], "reader484.v1")
        self.assertEqual(set(new) - set(old), {"no_timestamp_summary"})
        self.assertEqual(set(old) - set(new), set())
        for name in old:
            if name != "schema":
                self.assertEqual(old[name], new[name], name)

    def test_original_runs_remain_bounded(self):
        events = [[snapshot_packet(i, is_dummy=i % 2)]
                  for i in range(1100)]
        result = simulate(events)
        self.assertEqual(result["state"], "HOLD")
        self.assertEqual(result["outcome"], "deadline")
        self.assertEqual(result["phases"], {"decode": 550, "dummy": 550})
        self.assertEqual(len(result["callback_runs"]), 256)
        self.assertEqual(result["omitted_runs"], 844)
        self.assertEqual(result["no_timestamp_summary"], empty_summary())

    def test_original_timing_and_failure_checks(self):
        stale = simulate([[snapshot_packet(0, frontend_lag_ns=350_000_000)]])
        self.assertEqual(stale["outcome"], "stale")
        self.assertEqual(stale["packets"], 0)
        reversed_result = simulate([
            [snapshot_packet(1), snapshot_packet(0)]
        ])
        self.assertEqual(reversed_result["outcome"], "integrity")
        for error in ("integrity", "backlog", "stop", "unsupported",
                      "transport"):
            result = simulate([[snapshot_packet()], error, [snapshot_packet(1)]])
            self.assertEqual(result["outcome"], error)
            self.assertEqual(result["packets"], 1)
            self.assertEqual(result["state"], "HOLD")

    def test_invalid_budget_unchanged(self):
        for value in (True, None, 0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                reader484.collect(max_seconds=value)


if __name__ == "__main__":
    unittest.main()
