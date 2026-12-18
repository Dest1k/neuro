"""Synthetic TP4 evidence only. No server, worker or proof binary is started."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_qualification import qualify_window
from fleet_server_evidence import ServerEvidence, calls_sha256
if __package__:
    from . import test_fleet_qualification as q, test_verify_fleet_window as v
else:
    import test_fleet_qualification as q
    import test_verify_fleet_window as v

SOURCE_ID = "test-collector-42"
REQUEST_IDS = tuple(f"{i:032x}" for i in range(1, 11))


def correlate(data, *, buffered=False):
    """Populate an existing synthetic QualificationTests or decode_trial window."""
    data.pop("inference_errors", None)
    rows = [r for call in data["calls"] for r in call["batch"]]
    proxy, engine = [], []
    for i, (row, key) in enumerate(zip(rows, REQUEST_IDS, strict=True)):
        row.pop("server_itl_ms", None)
        row.update(request_id=key, request_id_confirmed=True, http_status=200, finish_reason="length")
        start = row.setdefault("post_begin_ns", row["start_ns"])
        row.setdefault("post_return_ns", start + 2)
        offsets = ((0, 40, 90, 150, 210) if data.get("decode") and not buffered
                   and row["last_ns"] - start > 210 * q.MS else (0, 3, 7, 12, 18))
        route = dict(request_id=key, engine_id=f"engine-{i}")
        proxy.append(dict(route, received_ns=start+1))
        commits = [dict(index=j, time_ns=start + 3 + delta * q.MS)
                   for j, delta in enumerate(offsets)]
        engine.append(dict(route, accepted_ns=start+2, finished_ns=commits[-1]["time_ns"]+1,
                           granularity="final_token", finish_reason="length", commits=commits))
    bounds = dict(first_ns=rows[0]["request_in_ns"], last_ns=rows[-1]["done_ns"])
    coverage = {name: dict(bounds, complete=True, resets=0, dropped=0, errors=0, oom=0, preemptions=0)
                for name in ("gateway", "engine", "rank0", "rank1", "rank2", "rank3")}
    for i in range(4):
        coverage[f"rank{i}"]["cuda_oom"] = 0
    return dict(bounds, schema="neuro.fleet.server.v1", source_id=SOURCE_ID,
                calls_sha256=calls_sha256(data["calls"]), clock="host_monotonic_ns",
                proxy=proxy, engine=engine, coverage=coverage)


def write_evidence(path, payload):
    """Tests pin synthetic data themselves. A real verifier needs an external pin."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    path.write_bytes(raw)
    return ServerEvidence(path, sha256(raw).hexdigest(), SOURCE_ID, REQUEST_IDS)


class ServerEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server.json"
        self.trial = q.QualificationTests()
        self.trial.setUp()
        self.window = self.trial.window
        self.limits = replace(self.trial.limits, require_request_ids=True)
        self.doc = correlate(self.window)
        self.pin = write_evidence(self.path, self.doc)

    def evaluate(self, pin, limits=None):
        return qualify_window(self.window, self.trial.verified, limits=limits or self.limits,
                              worker_evidence=self.trial.samples, server_evidence=pin)

    def rejected(self, pin):
        result = self.evaluate(pin)
        self.assertTrue(result["proof_ok"] and result["drain_ok"] and result["measurement_valid"])
        self.assertFalse(result["qualified"] or result["inference_slo_ok"] or result["sample_sufficient"])
        self.assertEqual(result["qualification_scope"], "server_evidence_invalid")
        self.assertEqual(result["baseline"]["server_itl_ms"]["n"], 0)

    def test_strict_server_events_preserve_existing_gates(self):
        original = deepcopy(self.window)
        self.doc["engine"].reverse()
        pin = write_evidence(self.path, self.doc)
        good = self.evaluate(pin)
        self.assertTrue(good["qualified"])
        self.assertEqual(good["request_binding"], "client_echo")
        self.assertEqual(good["qualification_scope"], "verified_server_events")
        for arm in ("baseline", "controlled"):
            self.assertEqual(good[arm]["server_itl_ms"]["n"], 16)
            self.assertEqual(good[arm]["server_itl_ms"]["p99"], 6)
        self.assertEqual(self.window, original)
        for override in (dict(require_request_ids=False), dict(latency="sse_gap_ms"),
                         dict(min_intervals=17), dict(max_drain_p99_ms=3)):
            self.assertFalse(self.evaluate(pin, replace(self.limits, **override))["qualified"])
        self.trial.verified["ok"] = False
        self.assertFalse(self.evaluate(pin)["qualified"])

    def test_no_self_attestation_or_policy_downgrade(self):
        self.window.update(server_evidence=self.doc, qualification_scope="verified_server_events")
        self.assertFalse(self.evaluate(None)["qualified"])
        self.rejected(self.doc)
        self.rejected(replace(self.pin, source_id="another"))
        self.rejected(replace(self.pin, sha256="0"*64))
        self.rejected(replace(self.pin, request_ids=REQUEST_IDS[::-1]))
        self.rejected(replace(self.pin, request_ids=REQUEST_IDS[:-1]))
        for call in self.window["calls"]:
            for row in call["batch"]:
                del row["request_id"], row["request_id_confirmed"]
                row["server_itl_ms"] = [3, 4, 5, 6]
        self.window["inference_errors"] = dict(oom=0, errors=0, preemptions=0)
        self.assertFalse(self.evaluate(self.pin, self.trial.limits)["qualified"])

    def test_sse_id_is_client_only_and_cannot_mix_routes_or_replace_token_times(self):
        rows = [r for call in self.window["calls"] for r in call["batch"]]
        for row in rows:
            row["request_id_mode"] = "json_sse"
        result = self.evaluate(None)
        self.assertEqual(result["request_binding"], "client_echo")
        self.assertEqual(result["qualification_scope"], "server_evidence_missing")
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)
        self.assertFalse(result["qualified"])
        self.rejected(self.pin)  # Prior header-mode capture has a different hash.
        self.doc["calls_sha256"] = calls_sha256(self.window["calls"])
        self.assertTrue(self.evaluate(write_evidence(self.path, self.doc))["qualified"])
        self.doc["engine"][1]["granularity"] = "step"
        self.rejected(write_evidence(self.path, self.doc))
        for mode in ("header", "unrecognised"):
            rows[-1]["request_id_mode"] = mode
            self.assertEqual(self.evaluate(None)["request_binding"], "invalid")

    def test_unsafe_or_malformed_file(self):
        self.path.unlink()
        self.rejected(self.pin)
        self.rejected(replace(self.pin, path=self.path.parent))
        raw = json.dumps(self.doc).encode()
        duplicate = raw.replace(b'"dropped": 0', b'"dropped": 4, "dropped": 0', 1)
        for invalid in (b"", b"{}", b"[]", b"null", b"\xff", duplicate, raw + b" " * (2 * 1024**2)):
            self.rejected(write_evidence(self.path, invalid))
        original = write_evidence(self.path, raw)
        self.path.write_bytes(raw + b" ")
        self.rejected(original)

    def test_exact_identity_and_window(self):
        for mutate in (
                lambda d: d.update(schema="other"), lambda d: d.update(clock="remote"),
                lambda d: d.update(source_id="other"), lambda d: d.update(first_ns=d["first_ns"]+1),
                lambda d: d.update(last_ns=d["last_ns"]-1), lambda d: d.update(calls_sha256=""),
                lambda d: d["proxy"].pop(0), lambda d: d["engine"].pop(),
                lambda d: d["proxy"].clear(), lambda d: d["engine"].clear(),
                lambda d: d["engine"][0].update(request_id=REQUEST_IDS[1]),
                lambda d: d["proxy"][1].update(engine_id="engine-0"),
                lambda d: d["engine"][2].update(engine_id="other"),
                lambda d: d["engine"][3].update(finish_reason="stop"),
                lambda d: d["proxy"][0].update(received_ns=0),
                lambda d: d["engine"][1].update(accepted_ns=0),
                lambda d: d["engine"][2].update(finished_ns=d["last_ns"]),
                lambda d: d["engine"][3].update(engine_id="")):
            doc = deepcopy(self.doc)
            mutate(doc)
            self.rejected(write_evidence(self.path, doc))
        self.window["calls"][1]["batch"][0]["first_ns"] += 1
        self.window["calls"][1]["batch"][0]["chunk_ns"][0] += 1
        self.rejected(write_evidence(self.path, self.doc))

    def test_no_packet_interpolation_missing_or_duplicate_tokens(self):
        for mutate in (
                lambda e: e.update(granularity="step"), lambda e: e.update(server_itl_ms=[3]*4),
                lambda e: e["commits"].clear(), lambda e: e["commits"].pop(),
                lambda e: e["commits"].append(e["commits"][-1]),
                lambda e: e["commits"][1].update(index=True),
                lambda e: e["commits"][1].update(index=0),
                lambda e: e["commits"][1].update(time_ns=e["commits"][0]["time_ns"]),
                lambda e: e["commits"][0].update(time_ns=1),
                lambda e: e["commits"][2].update(time_ns=3.0),
                lambda e: e["commits"][-1].update(time_ns=e["finished_ns"]+1)):
            for position in (0, 4, 8, 9):
                doc = deepcopy(self.doc)
                mutate(doc["engine"][position])
                self.rejected(write_evidence(self.path, doc))

    def test_post_bounds_and_external_plan_snapshot(self):
        plan = list(REQUEST_IDS)
        pin = replace(self.pin, request_ids=plan)
        plan.clear()
        self.assertTrue(self.evaluate(pin)["qualified"])
        row = self.window["calls"][0]["batch"][0]
        row.update(post_begin_ns=row["start_ns"] + 2, post_return_ns=row["start_ns"] + 3)
        self.doc["calls_sha256"] = calls_sha256(self.window["calls"])
        self.rejected(write_evidence(self.path, self.doc))  # gateway before POST
        doc = correlate(self.window)
        self.assertTrue(self.evaluate(write_evidence(self.path, doc))["qualified"])
        row["post_return_ns"] = row["first_ns"] + 1
        doc["calls_sha256"] = calls_sha256(self.window["calls"])
        self.rejected(write_evidence(self.path, doc))

    def test_error_coverage_including_all_ranks(self):
        for source in self.doc["coverage"]:
            doc = deepcopy(self.doc)
            del doc["coverage"][source]
            self.rejected(write_evidence(self.path, doc))
            for field, value in (("complete", 1), ("dropped", 1), ("resets", 1), ("errors", False),
                                 ("last_ns", self.doc["last_ns"]-1), ("first_ns", 1)):
                doc = deepcopy(self.doc)
                doc["coverage"][source][field] = value
                self.rejected(write_evidence(self.path, doc))
            for field in ("errors", "preemptions", "oom", "cuda_oom"):
                doc = deepcopy(self.doc)
                if field not in doc["coverage"][source]:
                    continue
                doc["coverage"][source][field] = 1
                bad = self.evaluate(write_evidence(self.path, doc))
                self.assertTrue(bad["sample_sufficient"])
                self.assertFalse(bad["inference_slo_ok"] or bad["qualified"])

    def test_contradictory_inline_and_real_latency_regression(self):
        self.window["inference_errors"] = dict(oom=1, errors=0, preemptions=0)
        self.rejected(self.pin)
        del self.window["inference_errors"]
        self.window["calls"][2]["batch"][0]["server_itl_ms"] = [1]*4
        self.doc["calls_sha256"] = calls_sha256(self.window["calls"])
        self.rejected(write_evidence(self.path, self.doc))
        self.doc = correlate(self.window)
        engine = self.doc["engine"][6]
        engine["commits"][-1]["time_ns"] += q.MS
        engine["finished_ns"] += q.MS
        result = self.evaluate(write_evidence(self.path, self.doc))
        self.assertTrue(result["sample_sufficient"])
        self.assertEqual(result["controlled"]["server_itl_ms"]["p99"], 7)
        self.assertFalse(result["inference_slo_ok"] or result["qualified"])

    def test_verify_capture_with_replayed_workers(self):
        fixture = v.VerificationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()  # synthetic proof subprocess
        fixture.decode_trial("healthy")
        root = fixture.root / "healthy"
        path = root / "result.json"
        data = json.loads(path.read_bytes())
        pin = write_evidence(self.path, correlate(data))
        path.write_text(json.dumps(data))
        self.assertFalse(v.fleet.verify_window(root, __file__, limits=self.limits)["qualified"])

        result = v.fleet.verify_window(root, __file__, limits=self.limits, server_evidence=pin)
        self.assertTrue(result["qualified"] and result["decode_overlap_ok"])

        # Keep the entire client timeline and equal baseline / controlled ITL.
        # Last commit at 23 ms, decode grant at 30 ms, receipt at 100 ms.
        buffered = write_evidence(self.path, correlate(data, buffered=True))
        result = v.fleet.verify_window(root, __file__, limits=self.limits, server_evidence=buffered)
        self.assertTrue(result["client_decode_overlap"]["verified_with_progress"])
        self.assertTrue(result["inference_slo_ok"])
        self.assertFalse(result["qualified"] or result["decode_overlap_ok"])
        self.assertEqual(result["decode_overlap"]["verified_with_progress"], 0)

    def test_explicit_post_bounds_required(self):
        row = self.window["calls"][0]["batch"][0]
        del row["post_begin_ns"], row["post_return_ns"]
        self.doc["calls_sha256"] = calls_sha256(self.window["calls"])
        self.rejected(write_evidence(self.path, self.doc))


if __name__ == "__main__":
    unittest.main()
