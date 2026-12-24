# SPDX-License-Identifier: MIT
import hashlib
import struct
import subprocess
import sys
import types
import unittest
from dataclasses import replace
from pathlib import Path


_REPOSITORY = Path(__file__).resolve().parents[4]
_PIN = "91f57ec32bd272cd2c868d967b9540cc81782419"


def _load_pinned(relative, expected_sha256, module_name):
    raw = subprocess.run(
        ["git", "show", f"{_PIN}:tools/experiments/gb202/decode359/{relative}"],
        cwd=_REPOSITORY,
        check=True,
        capture_output=True,
    ).stdout
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise RuntimeError(f"unexpected pinned source: {relative}")
    module = types.ModuleType(module_name)
    module.__file__ = f"{_PIN}:tools/experiments/gb202/decode359/{relative}"
    sys.modules[module_name] = module
    exec(compile(raw, module.__file__, "exec"), module.__dict__)
    return module


class Join382Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tap = _load_pinned(
            "tap359.py",
            "3d46667f396e834cb28b78b2c77ec11ddb56710fe61666e5040538423cd6daf3",
            "_join382_tap359",
        )
        cls.probe359 = _load_pinned(
            "probe359.py",
            "5fe6a8bebeafa620893578dccab3de0c3937e885763942cad332543c3bc3a25d",
            "_join382_probe359",
        )
        from join382 import JoinCoordinator
        cls.coordinator_type = JoinCoordinator

    def setUp(self):
        p = self.probe359
        self.plan = p.Plan(
            operation="op", revision=1, engine_generation="gen",
            rids=("0", "1"), width=1, begin_ns=1, end_ns=100,
            max_pulse_ns=100, ttft_ns=100, gap_ns=50, response_ns=100,
        )
        self.gateway = p.Gateway(
            at_ns=25, expires_ns=100, revision=1, rids=("0", "1"),
            isolated=True, demand_clear=True,
        )
        self.engine = p.Engine(
            at_ns=25, expires_ns=100, generation="gen", running=2,
            waiting=0, ctx_requests=0, ctx_tokens=0, generation_requests=2,
            generation_tokens=10, is_dummy=False, kv_permille=100,
            pressure_clear=True,
        )
        self.safety = p.Safety(
            at_ns=25, expires_ns=100, operation="op", protections_ok=True,
            hold_acked=True, stop_by_ns=60,
        )
        self.specs = tuple(
            {
                "rid": rid, "request_ns": 1, "body_sent_ns": 2,
                "progress_by_ns": 100, "active": True, "expires_ns": 100,
            }
            for rid in ("0", "1")
        )

    def make_coordinator(self, *, plan=None, gateway=None, engine=None,
                         safety=None, specs=None, captures=None):
        if captures is None:
            captures = tuple(
                self.tap.Capture(lambda _capture, _now: None, lambda: None)
                for _ in range(2)
            )
        probe = self.probe359.Probe(self.plan if plan is None else plan)
        coordinator = self.coordinator_type(
            probe=probe,
            captures=captures,
            gateway=self.gateway if gateway is None else gateway,
            engine=self.engine if engine is None else engine,
            safety=self.safety if safety is None else safety,
            specs=self.specs if specs is None else specs,
            snapshot_type=self.probe359.Snapshot,
            stream_type=self.probe359.Stream,
        )
        return coordinator, captures, probe

    @staticmethod
    def feed(capture, kind, stamp, count=-1, now=30, sequence=None):
        if sequence is None:
            sequence = capture.sequence + 1
        capture.feed(struct.pack("!cIQi", kind, sequence, stamp, count), now)

    def first_content(self, capture, sent, stamp, count=1):
        self.feed(capture, b"S", sent)
        self.feed(capture, b"T", stamp, count)

    def assert_unknown(self, result, reason):
        self.assertEqual(result, {"status": "unknown", "reason": reason})

    def test_requires_exactly_two_captures(self):
        _, captures, _ = self.make_coordinator()
        with self.assertRaises(ValueError):
            self.make_coordinator(captures=captures[:1], specs=self.specs[:1])

    def test_rejects_duplicate_capture(self):
        _, captures, _ = self.make_coordinator()
        with self.assertRaises(ValueError):
            self.make_coordinator(captures=(captures[0], captures[0]))

    def test_two_first_content_frames_make_one_decode_proposal(self):
        coordinator, captures, probe = self.make_coordinator()
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)

        result = coordinator.assess_once(30)

        self.assertIs(type(result), self.probe359.Proposal)
        self.assertEqual((result.duty, result.until_ns, result.reason),
                         ((1, 0, 0, 0), 60, "decode"))
        self.assert_unknown(coordinator.assess_once(30), "spent")
        self.assertEqual(probe.decide(30, None).reason, "spent")

    def test_cross_capture_permutation_preserves_the_decode(self):
        coordinator, captures, _ = self.make_coordinator()
        self.first_content(captures[1], 11, 21)
        self.first_content(captures[0], 10, 20)

        self.assertEqual(coordinator.assess_once(30).reason, "decode")

    def test_stale_control_cannot_confirm_a_later_first_content(self):
        stale_gateway = replace(self.gateway, at_ns=20)
        stale_engine = replace(self.engine, at_ns=20)
        coordinator, captures, _ = self.make_coordinator(
            gateway=stale_gateway, engine=stale_engine)
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)
        self.assertEqual(coordinator.assess_once(30).reason, "unconfirmed-stream")
        self.assert_unknown(coordinator.assess_once(30), "spent")

        fresh, captures, _ = self.make_coordinator(
            gateway=replace(self.gateway, at_ns=22),
            engine=replace(self.engine, at_ns=22),
        )
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)
        self.assertEqual(fresh.assess_once(30).reason, "decode")

    def test_missing_first_content_is_unknown_and_spends_the_attempt(self):
        coordinator, captures, _ = self.make_coordinator()
        self.first_content(captures[0], 10, 20)
        self.feed(captures[1], b"S", 11)

        self.assert_unknown(coordinator.assess_once(30), "incomplete-content")
        self.assert_unknown(coordinator.assess_once(30), "spent")

    def test_finish_after_first_content_is_not_a_decode(self):
        coordinator, captures, _ = self.make_coordinator()
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)
        self.feed(captures[0], b"Z", 30)

        self.assert_unknown(coordinator.assess_once(30), "finished")
        self.assert_unknown(coordinator.assess_once(30), "spent")

    def test_capture_order_failure_is_not_hidden(self):
        coordinator, captures, _ = self.make_coordinator()
        self.first_content(captures[0], 10, 20)
        self.feed(captures[1], b"S", 11, sequence=2)

        self.assertEqual(captures[1].reason, "order")
        self.assert_unknown(coordinator.assess_once(30), "order")

    def test_expired_evidence_is_unknown(self):
        coordinator, captures, _ = self.make_coordinator()
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)

        self.assert_unknown(coordinator.assess_once(100), "expired")

    def test_backdated_stream_expiry_is_unknown(self):
        specs = (dict(self.specs[0], expires_ns=20), self.specs[1])
        coordinator, captures, _ = self.make_coordinator(specs=specs)
        self.first_content(captures[0], 10, 20)
        self.first_content(captures[1], 11, 21)

        self.assert_unknown(coordinator.assess_once(30), "expired")

    def test_demand_and_close_revoke_without_a_second_chance(self):
        for method in ("demand", "close"):
            with self.subTest(method=method):
                coordinator, captures, _ = self.make_coordinator()
                self.first_content(captures[0], 10, 20)
                self.first_content(captures[1], 11, 21)
                result = getattr(coordinator, method)()
                self.assertIs(type(result), self.probe359.Proposal)
                self.assertEqual((result.duty, result.until_ns, result.reason),
                                 ((0, 0, 0, 0), 0, "revoked"))
                self.assert_unknown(coordinator.assess_once(30), "spent")

    def test_large_group_assembly_has_one_decision_and_exact_gaps(self):
        p = self.probe359
        plan = p.Plan(
            operation="op", revision=1, engine_generation="gen",
            rids=("0", "1"), width=1, begin_ns=1, end_ns=1000,
            max_pulse_ns=100, ttft_ns=100, gap_ns=50, response_ns=1000,
        )
        gateway = replace(self.gateway, at_ns=125, expires_ns=1000)
        engine = replace(self.engine, at_ns=125, expires_ns=1000)
        safety = replace(self.safety, at_ns=125, expires_ns=1000, stop_by_ns=160)
        specs = tuple(dict(spec, progress_by_ns=1000, expires_ns=1000)
                      for spec in self.specs)
        coordinator, captures, probe = self.make_coordinator(
            plan=plan, gateway=gateway, engine=engine, safety=safety, specs=specs)
        seen = []
        decide = probe.decide

        def record_decide(now, snapshot):
            seen.append(snapshot)
            return decide(now, snapshot)

        probe.decide = record_decide
        for index, capture in enumerate(captures):
            self.feed(capture, b"S", 10 + index, now=130)
            for offset in range(100):
                self.feed(capture, b"T", 20 + offset, offset + 1, now=130)

        self.assertEqual(coordinator.assess_once(130).reason, "decode")
        self.assert_unknown(coordinator.assess_once(130), "spent")
        self.assertEqual(len(seen), 1)
        self.assertEqual([stream.worst_gap_ns for stream in seen[0].streams], [1, 1])
        self.assertEqual([stream.first_text_ns for stream in seen[0].streams], [20, 20])
        self.assertEqual([stream.last_text_ns for stream in seen[0].streams], [119, 119])


if __name__ == "__main__":
    unittest.main()
