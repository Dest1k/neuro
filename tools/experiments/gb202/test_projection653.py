# SPDX-License-Identifier: MIT
"""CHAIN642 correction through the actual pinned TapPulse to Probe path."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest

REPO = Path(__file__).resolve().parents[3]
SOURCES = {
    "probe359": ("1ada3631d086a4769ba93995903e0c5103e4f20c",
                 "tools/experiments/gb202/decode359/probe359.py",
                 "5fe6a8bebeafa620893578dccab3de0c3937e885763942cad332543c3bc3a25d"),
    "tap359": ("1ada3631d086a4769ba93995903e0c5103e4f20c",
               "tools/experiments/gb202/decode359/tap359.py",
               "3d46667f396e834cb28b78b2c77ec11ddb56710fe61666e5040538423cd6daf3"),
}
PULSE_COMMIT = "f90e672"
PULSE_PATH = "tools/experiments/gb202/pulse508/pulse508.py"
PULSE_SHA = "9653be009c4dbce4445a6b291044aaaa71c3fa9eb5b2058a6674fbb363d71259"


class Projection653Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = {}
        for name, (commit, path, digest) in SOURCES.items():
            raw = subprocess.check_output(["git", "-C", str(REPO), "show", f"{commit}:{path}"])
            if sha256(raw).hexdigest() != digest:
                raise RuntimeError("unexpected pinned source")
            module = ModuleType(name)
            sys.modules[name] = module
            exec(compile(raw, f"pinned-{name}.py", "exec"), module.__dict__)
            modules[name] = module
        raw = subprocess.check_output(["git", "-C", str(REPO), "show", f"{PULSE_COMMIT}:{PULSE_PATH}"])
        if sha256(raw).hexdigest() != PULSE_SHA:
            raise RuntimeError("unexpected pinned TapPulse source")
        pulse = ModuleType("pulse508")
        sys.modules["pulse508"] = pulse
        exec(compile(raw, "pinned-pulse508.py", "exec"), pulse.__dict__)
        modules["pulse508"] = pulse
        cls.modules = modules

    def setUp(self):
        self.probe = self.modules["probe359"]
        self.now = 10_000_000_000
        now = self.now
        self.plan = self.probe.Plan("op", 1, "engine", ("rid",), 4,
                                    now - 1_000_000_000, now + 1_000_000_000,
                                    5_000_000, 50_000_000, 50_000_000, 1_000_000_000)
        self.gateway = self.probe.Gateway(now, now + 10_000_000, 1, ("rid",), True, True)
        self.engine = self.probe.Engine(now, now + 10_000_000, "engine", 1, 0, 0, 0,
                                        1, 1, False, 0, True)
        self.safety = self.probe.Safety(now, now + 10_000_000, "op", True, True,
                                        now + 5_000_000)
        self.stream = self.probe.Stream(
            now, now + 10_000_000, "rid", now - 100_000_000, now - 90_000_000,
            0, 0, 0, now + 10_000_000, True)
        self.result = SimpleNamespace(error=None, engine=self.engine,
                                      snapshot=SimpleNamespace(kind="snapshot"))
        self.groups = [(now - 80_000_000, 1), (now - 40_000_000, 7),
                       (now - 1_000_000, 13)]

        probe = self.probe
        plan = self.plan

        class Publisher:
            def __init__(self):
                self.sample = None
                self.revocations = 0

            def publish(self, sample, prepared, warm):
                self.sample = sample
                proposal = probe.Probe(plan).decide(sample.streams[0].at_ns, sample)
                if proposal.duty != (1, 1, 1, 1):
                    self.revoke()
                return proposal

            def revoke(self):
                self.revocations += 1
                return probe.Proposal((0, 0, 0, 0), 0, "revoked")

        class Feed:
            available = True

            def adapt(feed, result, **kwargs):
                return result.engine if feed.available else None

        self.publisher = Publisher()
        self.feed = Feed()
        self.errors = []
        self.tap = self.modules["pulse508"].TapPulse(
            self.publisher, self.feed, self.observe, self.plan,
            on_error=self.errors.append)

    def observe(self):
        return (self.result, self.now, True, (), (), self.gateway, self.safety,
                self.stream, (self.now, self.now, self.now))

    def sink(self):
        capture = SimpleNamespace(groups=self.groups)
        return self.tap.sink(capture, self.now)

    def test_tap_replaces_zero_fields_and_probe_accepts(self):
        proposal = self.sink()
        self.assertEqual(proposal.duty, (1, 1, 1, 1))
        stream = self.publisher.sample.streams[0]
        self.assertEqual(stream.first_text_ns, self.now - 80_000_000)
        self.assertEqual(stream.last_text_ns, self.now - 1_000_000)
        self.assertEqual(stream.worst_gap_ns, 40_000_000)
        self.assertEqual(self.publisher.revocations, 0)

    def test_zero_probe_guard_is_not_weakened(self):
        snapshot = self.probe.Snapshot(self.gateway, self.engine, self.safety,
                                       (self.stream,))
        result = self.probe.Probe(self.plan).decide(self.now, snapshot)
        self.assertEqual(result.duty, (0, 0, 0, 0))
        self.assertEqual(result.reason, "unconfirmed-stream")

    def test_actual_worst_gap_is_enforced(self):
        self.groups = [(self.now - 80_000_000, 1), (self.now - 1_000_000, 7)]
        proposal = self.sink()
        self.assertEqual(proposal.duty, (0, 0, 0, 0))
        self.assertEqual(proposal.reason, "group-quality")
        self.assertEqual(self.publisher.sample.streams[0].worst_gap_ns, 79_000_000)
        self.assertEqual(self.publisher.revocations, 1)

    def test_new_record_error_revokes_after_acceptance(self):
        self.assertEqual(self.sink().duty, (1, 1, 1, 1))
        self.result.error = "new-record"
        proposal = self.sink()
        self.assertEqual(proposal.duty, (0, 0, 0, 0))
        self.assertEqual(self.publisher.revocations, 1)

    def test_lost_engine_evidence_revokes_existing_proposal(self):
        self.assertEqual(self.sink().duty, (1, 1, 1, 1))
        self.feed.available = False
        proposal = self.sink()
        self.assertEqual(proposal.duty, (0, 0, 0, 0))
        self.assertEqual(self.publisher.revocations, 1)

    def test_expired_gateway_evidence_is_rejected(self):
        self.gateway = self.probe.Gateway(self.now, self.now - 1, 1, ("rid",), True, True)
        proposal = self.sink()
        self.assertEqual(proposal.duty, (0, 0, 0, 0))
        self.assertEqual(proposal.reason, "uncovered-source")
        self.assertEqual(self.publisher.revocations, 1)

    def test_closed_capture_revokes_and_never_calls_sink_again(self):
        tap = self.modules["tap359"]
        calls, revokes = [], []
        capture = tap.Capture(calls.append, lambda: revokes.append(True))
        capture.close("finished")
        capture.feed(b"not-a-frame", self.now)
        self.assertEqual(revokes, [True])
        self.assertEqual(calls, [])
        self.assertEqual(capture.reason, "finished")


if __name__ == "__main__":
    unittest.main()
