# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from capture430 import _phase_result, summarize_capture


SOURCE = os.environ.get("NEURO_SERIAL417_SOURCE")
SERVICE = os.environ.get("NEURO_SERVICE414_SOURCE")
ALIGN = Path(__file__).resolve().parents[1]
PROFILE = "7bb88136820be2449e105273a7f87458b5f48ddb60369520e6908239dfc3d137"
CONTENT = "8fde6d00e54b345c2a5e26caa2df48ab750cb2b336c476ff21269f266c154f5d"
BANNED = ('"rid"', '"cid"', '"inv"', '"seal"', '"body_sha256"',
          '"client_index"', '"request_id"', '"client_window"')


def fixture():
    plans, records = {}, {}
    for role, letter, offset, cached in (("OBS", "a", 0, 0), ("Q", "b", 100, 256)):
        plan = dict(rid=letter * 32, body_sha256=letter * 64,
                    prompt_tokens=371, completion_tokens=192,
                    answer_correct=True, assignment_match=True)
        plans[role] = plan
        first = offset + 28
        report = dict(plan, profile_sha256=PROFILE, content_sha256=CONTENT,
                      error=None, digest_match=True, ok=True, error_free=True,
                      http_status=200, max_tokens=192, finish_reason="length",
                      stream_id_consistent=True, cached_tokens=cached,
                      reasoning_tokens=0, start_ns=offset + 1,
                      headers_sent_ns=offset + 2, interim_ns=offset + 3,
                      body_ns=offset + 8, sent_ns=offset + 10,
                      headers_ns=offset + 16, content_first_ns=first,
                      content_last_ns=offset + 42, finish_reason_ns=offset + 42,
                      usage_ns=offset + 43, done_ns=offset + 44,
                      body_end_ns=offset + 45, eof_ns=offset + 46,
                      finish_ns=offset + 47,
                      chunk_ns=[first, offset + 35, offset + 42],
                      usage_samples=[[offset + 18, 0], [first, 64],
                                     [offset + 35, 136], [offset + 42, 192]])
        records[role] = dict(
            target=role, seal="seal", cid="container-" + role,
            inv="activation-" + role, plan=plan, partial=False,
            event=dict(rid=plan["rid"], code=0, report=report, at=offset + 50),
            clocks=dict(
                before=dict(boot_before_ns=offset + 1, monotonic_ns=offset + 1,
                            boot_after_ns=offset + 2, domain="synthetic"),
                after=dict(boot_before_ns=offset + 51, monotonic_ns=50,
                           boot_after_ns=offset + 52, domain="synthetic"),
            ),
        )
    activations = {role: (record["cid"], record["inv"])
                   for role, record in records.items()}
    ndjson = [
        json.dumps({"event": "bound", "origin_monotonic_ns": 1}),
        json.dumps({
            "schema": "reader359.v1", "outcome": "deadline", "elapsed_ns": 5000,
            "slice_start_ns": 0, "packets": 3,
            "phases": {"prefill": 1, "decode": 1, "mixed": 1},
            "omitted_runs": 0, "iteration_gaps": 0, "expiries": 0,
            "tail_expired": False,
            "callback_runs": [
                {"phase": phase, "first_ns": point, "last_ns": point, "count": 1}
                for phase, point in (("prefill", 10), ("decode", 20), ("mixed", 30))
            ],
        }),
        json.dumps({"event": "end", "state": "HOLD"}),
    ]
    return plans, records, activations, ndjson


class PublicShapeTest(unittest.TestCase):
    def test_attribution_must_be_a_known_public_value(self):
        with self.assertRaises(ValueError):
            _phase_result({"status": "unknown", "attribution": "secret"})

    def test_unknown_result_drops_extra_fields(self):
        result = _phase_result({"status": "unknown", "attribution": "unknown",
                                "extra": "secret"})
        self.assertEqual(result, {"status": "unknown", "attribution": "unknown"})


@unittest.skipUnless(SOURCE and SERVICE, "set NEURO_SERIAL417_SOURCE and NEURO_SERVICE414_SOURCE")
class Capture430Test(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SOURCE)
        sys.path.insert(0, str(Path(SOURCE).parent / "live19"))
        sys.path.insert(0, SERVICE)
        sys.path.insert(0, str(ALIGN / "align416"))
        sys.path.insert(0, str(ALIGN / "slicetime403"))
        from align416 import analyze_client_window
        self.align = analyze_client_window
        self.plans, self.records, self.activations, self.lines = fixture()

    def summarize(self, **changes):
        values = dict(seal="seal", activations=self.activations, plans=self.plans,
                      verified=True, same_recipe=True, lines=self.lines,
                      align=self.align, domain="synthetic")
        values.update(changes)
        return summarize_capture(self.records, **values)

    def test_pair_has_client_and_separate_observer_evidence(self):
        result = self.summarize()
        self.assertEqual(result["scope"], "serial_acceptance_only")
        self.assertIsNone(result["observer_minus_q"])
        phases = result["observer_phases"]
        self.assertEqual(phases["status"], "bounded")
        self.assertEqual(phases["outer"], {"start_ns": 5, "end_ns": 45})
        self.assertEqual(phases["inner"], {"start_ns": 7, "end_ns": 43})
        self.assertEqual(set(phases["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})

    def test_missing_trace_keeps_the_client_result(self):
        result = self.summarize(lines=[], align=None, domain=None)
        self.assertEqual(result["observer_phases"],
                         {"status": "unknown", "attribution": "unknown"})
        self.assertIn("ttfc_ns", result["measurements"]["OBS"])

    def test_mixed_operations_are_rejected(self):
        self.records["Q"]["seal"] = "another-operation"
        with self.assertRaises(ValueError):
            self.summarize()

    def test_public_output_has_no_raw_identifiers_or_extra_fields(self):
        raw = json.dumps(self.summarize(), sort_keys=True)
        for field in BANNED:
            with self.subTest(field=field):
                self.assertNotIn(field, raw)
        self.assertNotIn("container-OBS", raw)
        self.assertNotIn("activation-OBS", raw)
        self.assertNotIn("seal", raw)
        self.assertNotIn("synthetic", raw)

    def test_cli_emits_the_same_public_shape(self):
        plans, records, activations, lines = self.plans, self.records, self.activations, self.lines
        payload = dict(seal="seal", activations=activations, plans=plans,
                       records=records, verified=True, same_recipe=True,
                       ndjson=lines, domain="synthetic")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path),
                 "--serial-source", SOURCE, "--service-source", SERVICE,
                 "--align-source", str(ALIGN)],
                capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["observer_phases"]["status"], "bounded")
        for field in BANNED:
            self.assertNotIn(field, result.stdout)


if __name__ == "__main__":
    unittest.main()
