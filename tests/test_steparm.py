"""STEPARM1. Synthetic qualification only, no worker, network or live observation."""

import json
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import fleet_qualification as fq
import fleet_server_evidence as se
import test_fleet_server_evidence as fixture

# Ordered original cases on 6e23e2e97. Excludes tracebacks and the new diagnostic field.
LEGACY = "bf969adf551a60897a558b980c822a94762ec5f88b92d7d84f0480810af0ea86"
STRICT = {"max_p95_ratio": 1.05, "max_p99_ratio": 1.05}


def prepare(path, name="control", group=1, slot=0):
    trial = fixture.q.QualificationTests()
    trial.setUp()
    row = trial.window["calls"][group]["batch"][slot]
    if name == "one_chunk":
        row.update(chunks=1, first_ns=row["last_ns"], chunk_ns=[row["last_ns"]])
    if name in ("two_chunks", "one_token", "tie", "one_tick"):
        if name in ("tie", "one_tick"):
            # Keep both client observations after all five server commits.
            row["first_ns"] = row["last_ns"] - int(name == "one_tick")
        row.update(chunks=2, chunk_ns=[row["first_ns"], row["last_ns"]])
    if name == "one_token":
        row["completion_tokens"] = 1
    doc = fixture.correlate(trial.window)
    if name == "one_token":
        record = next(e for e in doc["engine"] if e["request_id"] == row["request_id"])
        record["commits"] = record["commits"][:1]
        record["finished_ns"] = record["commits"][0]["time_ns"] + 1
    return trial, fixture.write_evidence(path, doc), row


def evaluate(trial, pin, **ratios):
    return fq.qualify_window(
        trial.window,
        trial.verified,
        worker_evidence=trial.samples,
        server_evidence=pin,
        limits=replace(trial.limits, require_request_ids=True, **ratios),
    )


def observed(trial, pin):
    # Check actual calls, including whether the test file was opened, independently
    # of the reported state. Restore any pre-existing profiler even on an exception.
    calls = []
    watched = {
        fn.__code__: fn.__name__
        for fn in (fq._check_timeline, fq.stream_stats, se.read_server_evidence, se._load)
    }

    def record(frame, event, result):
        if event != "call":
            return
        if frame.f_code in watched:
            calls.append(watched[frame.f_code])
        if (
            pin is not None
            and frame.f_code is Path.open.__code__
            and frame.f_locals["self"] == pin.path
        ):
            calls.append("open:" + frame.f_locals["mode"])

    previous = sys.getprofile()
    try:
        sys.setprofile(record)
        verdict = evaluate(trial, pin)
    finally:
        sys.setprofile(previous)
    if verdict != evaluate(trial, pin):
        raise AssertionError("observer changed the verdict")
    return verdict, calls


def matrix():
    yield "control", 1, 0
    for name in ("two_chunks", "one_chunk", "one_token"):
        for group in range(8):
            for slot in range(2 if group in (3, 6) else 1):
                yield name, group, slot


class StepArm(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "synthetic.json"

    def test_matrix(self):
        previous = []
        rows = []
        for name, g, j in matrix():
            with self.subTest(case=name, group=g, slot=j):
                trial, pin, row = prepare(self.path, name, g, j)
                data = trial.window
                snapshot = deepcopy(data)
                if name == "one_token":
                    with self.assertRaises(ValueError):
                        se.read_server_evidence(data, pin)
                else:
                    records, _ = se.read_server_evidence(data, pin)
                    self.assertEqual(len(records), 10)
                    self.assertTrue(all(len(item[0]) == 4 for item in records.values()))
                if name in ("one_token", "one_chunk"):
                    with self.assertRaises(ValueError):
                        fq.stream_stats([row], include_server_itl=False)
                good, trace = observed(trial, pin)
                changed = ("0" if pin.sha256[0] != "0" else "1") + pin.sha256[1:]
                bad_pin = replace(pin, sha256=changed)
                bad, bad_trace = observed(trial, bad_pin)
                self.assertEqual(evaluate(trial, pin, **STRICT), good)
                self.assertEqual(evaluate(trial, bad_pin, **STRICT), bad)
                self.assertEqual(snapshot, data)
                self.assertEqual(sha256(self.path.read_bytes()).hexdigest(), pin.sha256)
                early = name == "one_chunk" or (name == "one_token" and 1 <= g <= 6)
                passed = name in ("two_chunks", "control")
                failure = None
                if early:
                    stage = (
                        "timeline"
                        if name == "one_chunk"
                        else "baseline"
                        if g <= 3
                        else "controlled"
                    )
                    failure = {"stage": stage, "group": g, "slot": j}
                for verdict, calls, ok in ((good, trace, passed), (bad, bad_trace, False)):
                    info = verdict["qualification_diagnostics"]
                    self.assertIs(info["server_supplied"], True)
                    self.assertEqual(info.get("client_failure"), failure)
                    self.assertEqual(
                        info["server_reader"],
                        "not_called" if early else "returned" if ok else "rejected",
                    )
                    for fn in ("read_server_evidence", "_load", "open:rb"):
                        self.assertEqual(calls.count(fn), int(not early))
                    self.assertEqual(verdict["measurement_valid"], not early)
                    self.assertTrue(verdict["proof_ok"] and verdict["drain_ok"])
                    for key in (
                        "drain_ms",
                        "hold_seen_ms",
                        "publish_ms",
                        "work_tail_ms",
                        "idle_recovery_ms",
                    ):
                        self.assertEqual(verdict[key]["n"], 3)
                    for key in ("qualified", "sample_sufficient", "inference_slo_ok"):
                        self.assertIs(verdict[key], ok)
                    for arm in ("baseline", "controlled"):
                        self.assertEqual(arm in verdict, not early)
                        if not early:
                            self.assertEqual(verdict[arm]["server_itl_ms"]["n"], 16 if ok else 0)
                rows.append(
                    {
                        "case": name,
                        "group": g,
                        "slot": j,
                        "diagnostics": good.pop("qualification_diagnostics"),
                        "bad_sha_reader": bad.pop("qualification_diagnostics")["server_reader"],
                        "file_opens": trace.count("open:rb"),
                        "scope": good["qualification_scope"],
                        "measurement_valid": good["measurement_valid"],
                        "qualified": good["qualified"],
                    }
                )
                previous.append(
                    {
                        "name": name,
                        "group": g,
                        "slot": j,
                        "verdict": good,
                        "trace": trace,
                        "bad_pin_trace": bad_trace,
                        "bad_pin_scope": bad["qualification_scope"],
                        "bad_pin_same_verdict": good == bad,
                    }
                )
        self.assertEqual(len(rows), 31)
        self.assertEqual(sha256(json.dumps(previous, sort_keys=True).encode()).hexdigest(), LEGACY)
        report = {
            "synthetic": True,
            "decode": False,
            "legacy_projection_sha256": LEGACY,
            "matching_limits": [
                {
                    "max_p95_ratio": trial.limits.max_p95_ratio,
                    "max_p99_ratio": trial.limits.max_p99_ratio,
                },
                STRICT,
            ],
            "cases": rows,
        }
        if GENERATE:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            self.assertEqual(
                report, json.loads((ROOT / "reports/steparm-20261219.json").read_bytes())
            )

    def test_separate_p95_and_p99_limits(self):
        # 20 observations put p95 at rank 19 and p99 at rank 20. Make two
        # controlled intervals exactly 1.05 times the 6 ms baseline, then
        # move one or both forward by 1 ns to isolate the two comparisons.
        trial = fixture.q.QualificationTests()
        trial.setUp()
        for call in trial.window["calls"][1:7]:
            for row in call["batch"]:
                row["completion_tokens"] = 6
        doc = fixture.correlate(trial.window)
        requests = {record["request_id"]: record for record in doc["engine"]}
        tails = []
        for call in trial.window["calls"][1:7]:
            for row in call["batch"]:
                record = requests[row["request_id"]]
                commits = record["commits"]
                stamp = commits[-1]["time_ns"] + 3_000_000
                commits.append({"index": 5, "time_ns": stamp})
                record["finished_ns"] = stamp + 1
                if call["controlled"] and len(tails) < 2:
                    tails.append(record)
        for over in range(3):
            with self.subTest(intervals_over_limit=over):
                for i, record in enumerate(tails):
                    commits = record["commits"]
                    stamp = commits[-2]["time_ns"] + 6_300_000 + int(i < over)
                    commits[-1]["time_ns"] = stamp
                    record["finished_ns"] = stamp + 1
                pin = fixture.write_evidence(self.path, doc)
                verdict = evaluate(trial, pin, **STRICT)
                self.assertTrue(verdict["measurement_valid"] and verdict["sample_sufficient"])
                self.assertEqual(verdict["qualification_diagnostics"]["server_reader"], "returned")
                for arm in ("baseline", "controlled"):
                    self.assertEqual(verdict[arm]["server_itl_ms"]["n"], 20)
                for percentile, rank in (("p95", 19), ("p99", 20)):
                    self.assertEqual(verdict["baseline"]["server_itl_ms"][percentile], 6)
                    self.assertEqual(
                        verdict["controlled"]["server_itl_ms"][percentile],
                        6.300001 if rank + over > 20 else 6.3,
                    )
                self.assertEqual(verdict["inference_slo_ok"], over == 0)
                self.assertEqual(verdict["qualified"], over == 0)
                # With the original p99 allowance of 1.07, only p95 can reject.
                self.assertEqual(evaluate(trial, pin)["qualified"], over < 2)

    def test_no_pin_and_absent_file(self):
        for name in ("control", "one_chunk"):
            trial, pin, _ = prepare(self.path, name)
            self.path.unlink()
            for supplied in (None, pin):
                result, trace = observed(trial, supplied)
                diag = result["qualification_diagnostics"]
                reached = name == "control" and supplied is not None
                self.assertIs(diag["server_supplied"], supplied is not None)
                self.assertEqual(diag["server_reader"], "rejected" if reached else "not_called")
                self.assertEqual(trace.count("read_server_evidence"), int(reached))
                self.assertEqual(trace.count("_load"), int(reached))
                self.assertNotIn("open:rb", trace)
                self.assertFalse(result["qualified"])

    def test_two_marks_equal_or_one_tick_apart(self):
        for name in ("tie", "one_tick"):
            trial, pin, _ = prepare(self.path, name, 0)
            verdict, trace = observed(trial, pin)
            self.assertEqual(verdict["qualified"], name == "one_tick")
            self.assertEqual(trace.count("open:rb"), int(name == "one_tick"))

    def test_group_failure_has_no_spurious_slot(self):
        trial, pin, _ = prepare(self.path)
        trial.window["calls"][3]["batch"][1]["request_in_ns"] -= 1
        diag = evaluate(trial, pin)["qualification_diagnostics"]
        self.assertEqual(diag["client_failure"], {"stage": "timeline", "group": 3})
        self.assertEqual(diag["server_reader"], "not_called")

    def test_no_client_diagnostic_injection(self):
        trial, pin, _ = prepare(self.path, "one_chunk", 6, 1)
        trial.window["qualification_diagnostics"] = {"server_reader": "returned"}
        diag = evaluate(trial, pin)["qualification_diagnostics"]
        self.assertEqual(
            diag,
            {
                "server_reader": "not_called",
                "server_supplied": True,
                "client_failure": {"stage": "timeline", "group": 6, "slot": 1},
            },
        )

    def test_read_success_is_distinct_from_later_failure(self):
        trial, pin, _ = prepare(self.path)
        original = fq.stream_stats

        def fail_correlation(rows, *, include_server_itl=True):
            if include_server_itl:
                raise ValueError("synthetic post-read failure")
            return original(rows, include_server_itl=False)

        with patch.object(fq, "stream_stats", side_effect=fail_correlation):
            result = evaluate(trial, pin)
        self.assertEqual(result["qualification_diagnostics"]["server_reader"], "returned")
        self.assertEqual(result["qualification_scope"], "server_evidence_invalid")
        self.assertFalse(result["qualified"])


GENERATE = __name__ == "__main__" and sys.argv[1:] == ["--report"]
if __name__ == "__main__":
    if GENERATE:
        unittest.main(argv=[sys.argv[0], "StepArm.test_matrix"])
    else:
        unittest.main()
