"""Offline verifier CLI contract. Synthetic clocks, no actual proof or service."""
from contextlib import redirect_stdout
from dataclasses import asdict, replace
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import test_fleet_server_evidence as fixtures
else:
    import test_fleet_server_evidence as fixtures


class EvidenceCLI(unittest.TestCase):
    def setUp(self):
        v = fixtures.v.VerificationTests()
        self.addCleanup(v.doCleanups)
        v.setUp()
        v.decode_trial("healthy")
        root = v.root / "healthy"
        self.capture = root / "result.json"
        data = json.loads(self.capture.read_bytes())
        self.raw = v.root / "server.json"
        pin = fixtures.write_evidence(self.raw, fixtures.correlate(data))
        self.capture.write_text(json.dumps(data))
        self.manifest = v.root / "pin.json"
        self.manifest.write_text(json.dumps(dict(sha256=pin.sha256, source_id=pin.source_id,
                                                 request_ids=pin.request_ids)))
        trial = fixtures.q.QualificationTests()
        trial.setUp()
        self.limits = v.root / "policy.json"
        self.limits.write_text(json.dumps(asdict(replace(trial.limits, require_request_ids=True))))
        self.base = ["verify", "--root", str(root), "--reference", __file__]
        self.policy = ["--qualification-limits", str(self.limits)]
        self.args = ["--server-evidence", str(self.raw), "--server-manifest", str(self.manifest)]

    def invoke(self, args, expected=1):
        output = io.StringIO()
        with patch.object(sys, "argv", self.base + args), redirect_stdout(output):
            self.assertEqual(fixtures.v.fleet.main(), expected)
        return json.loads(output.getvalue())

    def test_strict_real_cli(self):
        self.assertEqual(self.invoke(self.policy)["qualification_scope"], "server_evidence_missing")
        verdict = self.invoke(self.policy + self.args, 0)
        self.assertTrue(verdict["qualified"] and verdict["decode_overlap_ok"])
        self.assertEqual(verdict["qualification_scope"], "verified_server_events")
        self.raw.write_bytes(self.raw.read_bytes() + b"\n")
        self.assertEqual(self.invoke(self.policy + self.args)["qualification_scope"],
                         "server_evidence_invalid")

    def test_no_trust_from_capture(self):
        for args in (self.args, self.policy + self.args[:2], self.policy + self.args[2:]):
            self.assertFalse(self.invoke(args)["ok"])
        bad = self.capture.parent / "pin.json"
        bad.write_bytes(self.manifest.read_bytes())
        self.assertFalse(self.invoke(self.policy + self.args[:-1] + [str(bad)])["ok"])

    def test_duplicate_keys_not_silently_overwritten(self):
        for path, key in [(self.capture, "finished"), (self.manifest, "sha256"),
                          (self.limits, "require_request_ids")]:
            original = path.read_text()
            path.write_text('{"' + key + '":null,' + original[1:])
            self.assertFalse(self.invoke(self.policy + self.args)["ok"])
            path.write_text(original)


if __name__ == "__main__":
    unittest.main()
