# SPDX-License-Identifier: MIT
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from capture430 import _phase_result, summarize_capture, summarize_observer, summarize_pairview, summarize_snapshot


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
        first = offset + (28 if role == "OBS" else 24)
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
        json.dumps({"event": "bound", "state": "HOLD", "origin_monotonic_ns": 1,
                    "generation": 359}),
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



@unittest.skipUnless(SOURCE and SERVICE, "set NEURO_SERIAL417_SOURCE and NEURO_SERVICE414_SOURCE")
class Trace438Test(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SOURCE)
        sys.path.insert(0, str(Path(SOURCE).parent / "live19"))
        sys.path.insert(0, SERVICE)
        sys.path.insert(0, str(ALIGN / "align416"))
        sys.path.insert(0, str(ALIGN / "slicetime403"))
        from align416 import analyze_client_window
        self.align = analyze_client_window
        self.plans, self.records, _, self.lines = fixture()
        self.record = self.records["OBS"]

    def observe(self, *, record=None, lines=None, align="keep", domain="synthetic",
                generation=359):
        return summarize_observer(
            self.record if record is None else record,
            self.lines if lines is None else lines,
            generation=generation,
            align=self.align if align == "keep" else align,
            domain=domain,
            verified=True,
        )

    def test_explicit_observer_mode_preserves_actual_phases(self):
        result = self.observe()
        self.assertEqual(result["scope"], "observer_evidence_only")
        self.assertTrue(result["retained_complete"])
        self.assertFalse(result["tail_unknown"])
        self.assertEqual(set(result["observer_phases"]["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})
        self.assertNotIn("measurements", result)

    def test_missing_q_never_triggers_automatic_fallback(self):
        with self.assertRaises(ValueError):
            summarize_capture({"OBS": self.record}, seal="seal",
                              activations={"OBS": ("container-OBS", "activation-OBS")},
                              plans={"OBS": self.plans["OBS"]},
                              verified=True, same_recipe=True,
                              lines=self.lines, align=self.align, domain="synthetic")
        result = self.observe()
        self.assertEqual(result["observer_phases"]["status"], "bounded")
        self.assertNotIn("observer_minus_q", result)

    def test_bound_alone_is_not_phase_evidence(self):
        result = self.observe(lines=[json.dumps({"event": "bound",
                                                "origin_monotonic_ns": 1,
                                                "generation": 359}),
                                   json.dumps({"event": "end", "state": "HOLD"})])
        self.assertEqual(result["observer_phases"]["inner_analysis"]["outcome"], "no_data")
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])

    def test_generation_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.observe(generation=360)

    def test_incomplete_tail_retains_evidence_without_claiming_completion(self):
        incomplete = json.loads(self.lines[1])
        incomplete["outcome"] = "stale"
        result = self.observe(lines=[self.lines[0], json.dumps(incomplete)])
        self.assertEqual(result["observer_phases"]["status"], "bounded")
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])
        self.assertEqual(result["observer_phases"]["inner_analysis"]["outcome"],
                         "incomplete")
        self.assertEqual(set(result["observer_phases"]["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})

    def test_missing_domain_is_unknown_not_zero(self):
        result = self.observe(align=None, domain=None)
        self.assertEqual(result["observer_phases"],
                         {"status": "unknown", "attribution": "unknown"})
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])

    def test_observer_output_has_no_identifiers_or_pair_metrics(self):
        raw = json.dumps(self.observe())
        for field in BANNED:
            with self.subTest(field=field):
                self.assertNotIn(field, raw)
        self.assertNotIn("observer_minus_q", raw)
        self.assertNotIn("measurements", raw)

    def test_cli_requires_explicit_observer_mode_for_missing_q(self):
        payload = dict(seal="seal",
                       activations={"OBS": ("container-OBS", "activation-OBS")},
                       plans={"OBS": self.plans["OBS"]},
                       records={"OBS": self.record}, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic", generation=359)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            base = [sys.executable, "-B", str(tool), str(path),
                    "--serial-source", SOURCE, "--service-source", SERVICE,
                    "--align-source", str(ALIGN)]
            pair = subprocess.run(base, capture_output=True, text=True)
            observer = subprocess.run([*base, "--observer-only"],
                                      capture_output=True, text=True)
        self.assertNotEqual(pair.returncode, 0)
        self.assertEqual(observer.returncode, 0, observer.stderr)
        result = json.loads(observer.stdout)
        self.assertEqual(result["scope"], "observer_evidence_only")
        self.assertNotIn("measurements", result)



@unittest.skipUnless(SOURCE and SERVICE, "set NEURO_SERIAL417_SOURCE and NEURO_SERVICE414_SOURCE")
class TraceJoin442Test(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SOURCE)
        sys.path.insert(0, str(Path(SOURCE).parent / "live19"))
        sys.path.insert(0, SERVICE)
        sys.path.insert(0, str(ALIGN / "align416"))
        sys.path.insert(0, str(ALIGN / "slicetime403"))
        from align416 import analyze_client_window
        self.align = analyze_client_window
        self.plans, self.records, _, self.lines = fixture()
        self.record = self.records["OBS"]
        self.raw = b"".join(line.encode("ascii") + b"\n" for line in self.lines)

    def metadata(self):
        first = json.loads(self.lines[0])
        return {
            "bytes": len(self.raw),
            "sha256": hashlib.sha256(self.raw).hexdigest(),
            "trailing_bytes": 0,
            "header": first,
            "cid": self.record["cid"],
            "inv": self.record["inv"],
            "rid": self.record["plan"]["rid"],
            "seal": self.record["seal"],
            "source": "boot400.ndjson",
        }

    def summarize(self, *, snapshot=None, raw=None, generation=359):
        return summarize_snapshot(
            self.raw if raw is None else raw,
            self.metadata() if snapshot is None else snapshot,
            record=self.record, generation=generation,
            align=self.align, domain="synthetic", verified=True,
        )

    def test_valid_snapshot_has_observer_and_client_evidence(self):
        result = self.summarize()
        self.assertEqual(result["scope"], "observer_evidence_only")
        self.assertTrue(result["retained_complete"])
        self.assertFalse(result["tail_unknown"])
        self.assertEqual(set(result["observer_phases"]["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})
        self.assertNotIn("measurements", result)

    def test_trailing_bytes_forces_unknown_tail_not_failure(self):
        snapshot = dict(self.metadata(), trailing_bytes=7)
        result = self.summarize(snapshot=snapshot)
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])
        self.assertEqual(set(result["observer_phases"]["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})

    def test_length_and_hash_substitution_are_rejected(self):
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), bytes=1))
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), sha256="0" * 64))

    def test_activation_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), cid="other"))
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), inv="other"))
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), seal="other"))
        with self.assertRaises(ValueError):
            self.summarize(snapshot=dict(self.metadata(), rid="other"))

    def test_header_substitution_is_rejected(self):
        snapshot = self.metadata()
        snapshot["header"] = dict(snapshot["header"], origin_monotonic_ns=2)
        with self.assertRaises(ValueError):
            self.summarize(snapshot=snapshot)

    def test_bool_and_float_generation_are_not_accepted_as_one(self):
        for generation in (True, 1.0):
            with self.subTest(generation=generation):
                snapshot = self.metadata()
                snapshot["header"] = dict(snapshot["header"], generation=generation)
                with self.assertRaises(ValueError):
                    self.summarize(snapshot=snapshot)

    def test_bool_and_float_snapshot_origin_are_rejected(self):
        for origin in (True, 1.0):
            with self.subTest(origin=origin):
                snapshot = self.metadata()
                snapshot["header"] = dict(snapshot["header"],
                                          origin_monotonic_ns=origin)
                with self.assertRaises(ValueError):
                    self.summarize(snapshot=snapshot)

    def test_missing_end_remains_incomplete(self):
        raw = b"".join(line.encode("ascii") + b"\n" for line in self.lines[:-1])
        snapshot = dict(self.metadata(), bytes=len(raw),
                        sha256=hashlib.sha256(raw).hexdigest())
        result = self.summarize(raw=raw, snapshot=snapshot)
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])

    def test_raw_identifiers_are_not_emitted(self):
        raw = json.dumps(self.summarize())
        for field in BANNED:
            with self.subTest(field=field):
                self.assertNotIn(field, raw)

    def test_cli_snapshot_mode(self):
        payload = dict(seal="seal",
                       activations={"OBS": ("container-OBS", "activation-OBS")},
                       plans={"OBS": self.plans["OBS"]},
                       records={"OBS": self.record}, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic", generation=359,
                       snapshot=self.metadata())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--snapshot",
                 "--serial-source", SOURCE, "--service-source", SERVICE,
                 "--align-source", str(ALIGN)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["scope"], "observer_evidence_only")



@unittest.skipUnless(SOURCE and SERVICE, "set NEURO_SERIAL417_SOURCE and NEURO_SERVICE414_SOURCE")
class PairView447Test(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SOURCE)
        sys.path.insert(0, str(Path(SOURCE).parent / "live19"))
        sys.path.insert(0, SERVICE)
        sys.path.insert(0, str(ALIGN / "align416"))
        sys.path.insert(0, str(ALIGN / "slicetime403"))
        from align416 import analyze_client_window
        self.align = analyze_client_window
        self.plans, self.records, self.activations, self.lines = fixture()
        self.record = self.records["OBS"]
        self.raw = b"".join(line.encode("ascii") + b"\n" for line in self.lines)
        first = json.loads(self.lines[0])
        self.snapshot = {
            "bytes": len(self.raw),
            "sha256": hashlib.sha256(self.raw).hexdigest(),
            "trailing_bytes": 0,
            "header": first,
            "cid": self.record["cid"],
            "inv": self.record["inv"],
            "rid": self.record["plan"]["rid"],
            "seal": self.record["seal"],
            "source": "boot400.ndjson",
        }

    def summarize(self, *, raw="keep", snapshot="keep"):
        return summarize_pairview(
            self.records,
            self.raw if raw == "keep" else raw,
            self.snapshot if snapshot == "keep" else snapshot,
            seal="seal", activations=self.activations, plans=self.plans,
            generation=359, align=self.align, domain="synthetic",
            verified=True, same_recipe=True,
        )

    def test_valid_pair_view_unifies_client_and_observer_evidence(self):
        result = self.summarize()
        self.assertEqual(result["scope"], "serial_acceptance_only")
        self.assertTrue(result["retained_complete"])
        self.assertFalse(result["tail_unknown"])
        self.assertEqual(result["observer_phases"]["status"], "bounded")
        self.assertEqual(set(result["observer_phases"]["inner_analysis"]["phases"]),
                         {"prefill", "decode", "mixed"})

    def test_missing_snapshot_preserves_client_times(self):
        result = self.summarize(raw=None, snapshot=None)
        self.assertIn("ttfc_ns", result["measurements"]["OBS"])
        self.assertEqual(result["observer_phases"],
                         {"status": "unknown", "attribution": "unknown"})
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])

    def test_corrupt_snapshot_does_not_hide_client_or_substitute_observer(self):
        for snapshot in (dict(self.snapshot, sha256="0" * 64),
                         dict(self.snapshot, cid="other"),
                         dict(self.snapshot, source="other")):
            with self.subTest(snapshot=snapshot):
                result = self.summarize(snapshot=snapshot)
                self.assertIn("ttfc_ns", result["measurements"]["OBS"])
                self.assertEqual(result["observer_phases"],
                                 {"status": "unknown", "attribution": "unknown"})
                self.assertTrue(result["tail_unknown"])

    def test_trailing_bytes_keeps_pair_but_marks_incomplete(self):
        result = self.summarize(snapshot=dict(self.snapshot, trailing_bytes=3))
        self.assertEqual(result["observer_phases"]["status"], "bounded")
        self.assertFalse(result["retained_complete"])
        self.assertTrue(result["tail_unknown"])

    def test_cli_missing_snapshot_does_not_require_generation(self):
        payload = dict(seal="seal", activations=self.activations, plans=self.plans,
                       records=self.records, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--pair-view",
                 "--serial-source", SOURCE, "--service-source", SERVICE,
                 "--align-source", str(ALIGN)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertIn("ttfc_ns", output["measurements"]["OBS"])
        self.assertEqual(output["observer_phases"],
                         {"status": "unknown", "attribution": "unknown"})

    def test_cli_bad_optional_serialization_preserves_client_not_snapshot(self):
        for ndjson in (None, [None], ["α"], {"line": "x"}):
            with self.subTest(ndjson=ndjson):
                payload = dict(seal="seal", activations=self.activations,
                               plans=self.plans, records=self.records,
                               verified=True, same_recipe=True,
                               ndjson=ndjson, domain="synthetic", generation=359,
                               snapshot=self.snapshot)
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "input.json"
                    path.write_text(json.dumps(payload))
                    tool = ALIGN / "capture430" / "capture430.py"
                    result = subprocess.run(
                        [sys.executable, "-B", str(tool), str(path), "--pair-view",
                         "--serial-source", SOURCE, "--service-source", SERVICE,
                         "--align-source", str(ALIGN)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = json.loads(result.stdout)
                self.assertIn("ttfc_ns", output["measurements"]["OBS"])
                self.assertEqual(output["observer_phases"],
                                 {"status": "unknown", "attribution": "unknown"})
                self.assertTrue(output["tail_unknown"])

    def test_strict_snapshot_rejects_bad_serialization(self):
        for ndjson in (None, [None], ["α"], {"line": "x"}):
            with self.subTest(ndjson=ndjson):
                payload = dict(seal="seal", activations=self.activations,
                               plans=self.plans, records=self.records,
                               verified=True, same_recipe=True,
                               ndjson=ndjson, domain="synthetic", generation=359,
                               snapshot=self.snapshot)
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "input.json"
                    path.write_text(json.dumps(payload))
                    tool = ALIGN / "capture430" / "capture430.py"
                    result = subprocess.run(
                        [sys.executable, "-B", str(tool), str(path), "--snapshot",
                         "--serial-source", SOURCE, "--service-source", SERVICE,
                         "--align-source", str(ALIGN)], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)

    def test_bad_optional_serialization_does_not_hide_invalid_pair(self):
        self.records["Q"]["seal"] = "another-operation"
        payload = dict(seal="seal", activations=self.activations,
                       plans=self.plans, records=self.records,
                       verified=True, same_recipe=True,
                       ndjson=None, domain="synthetic", generation=359,
                       snapshot=self.snapshot)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--pair-view",
                 "--serial-source", SOURCE, "--service-source", SERVICE,
                 "--align-source", str(ALIGN)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)

    def test_invalid_client_pair_has_no_pair_or_observer_result(self):
        self.records["Q"]["seal"] = "another-operation"
        with self.assertRaises(ValueError):
            self.summarize()

    def test_public_pair_view_has_no_identifiers(self):
        raw = json.dumps(self.summarize())
        for field in BANNED:
            with self.subTest(field=field):
                self.assertNotIn(field, raw)

    def test_cli_pair_view(self):
        payload = dict(seal="seal", activations=self.activations, plans=self.plans,
                       records=self.records, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic", generation=359,
                       snapshot=self.snapshot)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--pair-view",
                 "--serial-source", SOURCE, "--service-source", SERVICE,
                 "--align-source", str(ALIGN)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["scope"], "serial_acceptance_only")
        self.assertEqual(output["observer_phases"]["status"], "bounded")
        self.assertNotIn("measurements", output["observer_phases"])



class PairLag456Test(PairView447Test):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(Path(SOURCE).parent / "usage237"))
        self.records["Q"]["event"]["report"]["cached_tokens"] = 0

    def summarize(self, *, raw="keep", snapshot="keep", tolerance_ns=None):
        return summarize_pairview(
            self.records,
            self.raw if raw == "keep" else raw,
            self.snapshot if snapshot == "keep" else snapshot,
            seal="seal", activations=self.activations, plans=self.plans,
            generation=359, align=self.align, domain="synthetic",
            verified=True, same_recipe=True, tolerance_ns=tolerance_ns,
        )

    def test_optional_lag_matches_existing_grouplag(self):
        result = self.summarize(tolerance_ns=1)
        start = result["group_lag"]["relative_to_start"]
        first = result["group_lag"]["relative_to_first_group"]
        self.assertEqual(start["compare"], {
            "total": 192, "max_lag_ns": 4, "max_lead_ns": 0,
            "late_count": 64, "lag_area_ns": 256,
        })
        self.assertEqual(start["run_lag"], (1, 64, 192))
        self.assertEqual(first["compare"]["max_lead_ns"], 4)
        self.assertEqual(first["run_lag"], (0, 0, 0))

    def test_no_tolerance_leaves_output_unchanged(self):
        result = self.summarize()
        self.assertNotIn("group_lag", result)

    def test_middle_lag_with_same_first_and_end(self):
        self.record["event"]["report"].update(
            content_first_ns=24,
            chunk_ns=[24, 39, 42],
            usage_samples=[[18, 0], [24, 64], [39, 136], [42, 192]],
        )
        result = self.summarize(tolerance_ns=1)
        for series in result["group_lag"].values():
            self.assertEqual(series["run_lag"], (65, 136, 216))
        self.assertEqual(result["observer_minus_q"]["ttfc_ns"], 0)
        self.assertEqual(result["observer_minus_q"]["full_ns"], 0)
        result = self.summarize(tolerance_ns=4)
        for series in result["group_lag"].values():
            self.assertEqual(series["run_lag"], (0, 0, 0))

    def test_different_group_sizes_and_counts(self):
        self.record["event"]["report"].update(
            content_first_ns=24, chunk_ns=[24, 42],
            usage_samples=[[18, 0], [24, 80], [42, 192]],
        )
        for series in self.summarize(tolerance_ns=0)["group_lag"].values():
            self.assertEqual(series["compare"], {
                "total": 192, "max_lag_ns": 7, "max_lead_ns": 11,
                "late_count": 56, "lag_area_ns": 392,
            })
            self.assertEqual(series["run_lag"], (81, 136, 392))

    def test_missing_groups_and_incomparable_cache_return_none(self):
        self.record["event"]["report"]["usage_samples"] = []
        self.assertIsNone(self.summarize(tolerance_ns=0)["group_lag"])
        self.records["Q"]["event"]["report"]["cached_tokens"] = 256
        result = self.summarize(tolerance_ns=0)
        self.assertIsNone(result["observer_minus_q"])
        self.assertIsNone(result["group_lag"])
        self.assertIn("ttfc_ns", result["measurements"]["OBS"])

    def test_invalid_tolerance_rejected_before_compare_early_returns(self):
        original_samples = self.record["event"]["report"]["usage_samples"]
        for case in ("valid_pair", "incomparable_cache", "missing_groups"):
            self.records["Q"]["event"]["report"]["cached_tokens"] = (
                256 if case == "incomparable_cache" else 0)
            self.record["event"]["report"]["usage_samples"] = (
                [] if case == "missing_groups" else original_samples)
            for tolerance_ns in (True, -1, 1.5):
                with self.subTest(case=case, tolerance_ns=tolerance_ns):
                    with self.assertRaises(ValueError):
                        self.summarize(tolerance_ns=tolerance_ns)

    def test_cli_negative_lag_rejected_before_compare_early_returns(self):
        original_samples = self.record["event"]["report"]["usage_samples"]
        for case in ("incomparable_cache", "missing_groups"):
            with self.subTest(case=case):
                self.records["Q"]["event"]["report"]["cached_tokens"] = (
                    256 if case == "incomparable_cache" else 0)
                self.record["event"]["report"]["usage_samples"] = (
                    [] if case == "missing_groups" else original_samples)
                payload = dict(seal="seal", activations=self.activations,
                               plans=self.plans, records=self.records,
                               verified=True, same_recipe=True, ndjson=self.lines,
                               domain="synthetic", generation=359, snapshot=self.snapshot)
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "input.json"
                    path.write_text(json.dumps(payload))
                    tool = ALIGN / "capture430" / "capture430.py"
                    result = subprocess.run(
                        [sys.executable, "-B", str(tool), str(path), "--pair-view",
                         "--lag-ns", "-1", "--serial-source", SOURCE,
                         "--service-source", SERVICE, "--align-source", str(ALIGN)],
                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("tolerance_ns", result.stderr)

    def test_cli_lag_flag_and_default_shape(self):
        payload = dict(seal="seal", activations=self.activations, plans=self.plans,
                       records=self.records, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic", generation=359,
                       snapshot=self.snapshot)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--pair-view",
                 "--lag-ns", "0", "--serial-source", SOURCE,
                 "--service-source", SERVICE, "--align-source", str(ALIGN)],
                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertIn("relative_to_start", output["group_lag"])
        self.assertNotIn("tolerance_ns", result.stdout)

    def test_cli_usage_source_does_not_require_serial_source_flag(self):
        payload = dict(seal="seal", activations=self.activations, plans=self.plans,
                       records=self.records, verified=True, same_recipe=True,
                       ndjson=self.lines, domain="synthetic", generation=359,
                       snapshot=self.snapshot)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(payload))
            tool = ALIGN / "capture430" / "capture430.py"
            environment = dict(os.environ, PYTHONPATH=os.pathsep.join((SOURCE, SERVICE)))
            environment.pop("NEURO_SERIAL417_SOURCE", None)
            result = subprocess.run(
                [sys.executable, "-B", str(tool), str(path), "--pair-view",
                 "--lag-ns", "0", "--usage-source", str(Path(SOURCE).parent / "usage237"),
                 "--service-source", SERVICE, "--align-source", str(ALIGN)],
                capture_output=True, text=True, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("relative_to_start", json.loads(result.stdout)["group_lag"])


if __name__ == "__main__":
    unittest.main()
