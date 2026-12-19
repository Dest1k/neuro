"""Offline STEPSINGLE1 contract and saved-prefix counters."""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fleet_stream_summary as summary
import replay_stepsingle as replay


class StepSingle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (
            patch("socket.socket", side_effect=AssertionError("network")),
            patch("socket.getaddrinfo", side_effect=AssertionError("resolver")),
            patch("subprocess.Popen", side_effect=AssertionError("process")),
            patch("threading.Thread.start", side_effect=AssertionError("background thread")),
            patch("time.sleep", side_effect=AssertionError("wall clock wait")),
        ):
            cls.report = replay.suite()
        cls.rows = cls.report["diagnostics"]

    def test_exact_capture_and_original(self):
        saved = (ROOT / "reports/stepsingle-20261219.json").read_bytes()
        self.assertEqual(replay.render(self.report), saved)
        original = self.report["original"]
        self.assertEqual(sha256(replay.render(original)).hexdigest(), replay.ORIGINAL)
        self.assertEqual(len(original["samples"]), 6)
        self.assertEqual(len(original["batch_controls"]), 3)
        self.assertEqual(len(self.rows), 20)

    def test_same_text_and_count(self):
        for name, accepted, passed in (
            ("one_fragment", 1, False),
            ("two_fragments", 2, True),
            ("trailing_space", 2, True),
            ("tied_marks", 2, False),
        ):
            with self.subTest(case=name):
                sample = self.report["original"]["samples"][name]
                self.assertEqual("".join(sample["content"]), "AB ")
                self.assertEqual(sample["completion_tokens"], 3)
                self.assertEqual(sample["accepted_chunks"], accepted)
                self.assertTrue(sample["ok"] and sample["ttft_present"])
                self.assertEqual(sample["itl_est_present"], passed)
                self.assertEqual(self.rows[name]["offline_binding"], "client_echo")
                self.assertEqual(
                    self.rows[name]["outcome"],
                    "reached simulated drain" if passed else "stream failed",
                )
        self.assertEqual(
            self.rows["tied_marks"]["saved_prefix"]["no_estimate"], {"coincident_marks": 1}
        )

    def test_unavailable_estimates(self):
        for name in (
            "one_token",
            "split_one_token",
            "one_fragment",
            "visible_base",
            "leading_space",
        ):
            with self.subTest(case=name):
                case = self.rows[name]
                self.assertEqual(case["outcome"], "stream failed")
                self.assertIsNone(case["binding_checked"])
                self.assertEqual(case["offline_binding"], "client_echo")
                prefix = case["saved_prefix"]
                self.assertEqual(
                    prefix["no_estimate"], {"one_token" if "token" in name else "one_chunk": 1}
                )
                self.assertEqual(prefix["streams"]["ok_with_ttft"], 1)
                self.assertEqual(
                    prefix["streams"]["ok_single_chunk"], int(name != "split_one_token")
                )
                self.assertEqual(prefix["streams"]["itl_est_present"], 0)

    def test_binding_and_event_are_separate(self):
        for name in ("trailing_space_no_http", "two_fragments_no_http", "repeated_id"):
            row = self.rows[name]
            self.assertEqual(row["stream_check"], "pass")
            self.assertEqual(row["binding_checked"], "invalid")
            self.assertEqual(row["outcome"], "invalid request ID binding")
        row = self.rows["missing_signal"]
        self.assertEqual(row["binding_checked"], "client_echo")
        self.assertEqual(row["outcome"], "missing first token event")

    def test_mixed_and_short_batch_preserve_denominator(self):
        for name, accepted, estimates, missing in [
            ("mixed", 5, 4, 0),
            ("pair", 5, 5, 0),
            ("short_batch", 4, 4, 1),
        ]:
            row = self.rows[name]
            self.assertEqual(row["stream_check"], "pass" if name == "pair" else "stream failed")
            prefix = row["saved_prefix"]
            self.assertFalse(prefix["reported_finished"])
            self.assertEqual(prefix["saved_calls"], 4)
            streams = prefix["streams"]
            self.assertEqual(row["target_call"]["expected"], 2)
            self.assertEqual(row["target_call"]["returned"], accepted - 3)
            self.assertEqual(row["target_call"]["itl_est_present"], estimates - 3)
            self.assertEqual(streams["expected"], 5)
            self.assertEqual(streams["missing"], missing)
            self.assertEqual(streams["returned"], accepted)
            self.assertEqual(streams["ok_with_ttft"], accepted)
            self.assertEqual(streams["itl_est_present"], estimates)

    def test_ttft_survives_failure(self):
        sample = self.rows["missing_usage"]["saved_prefix"]
        self.assertEqual(sample["no_estimate"], {"failed_stream": 1})
        self.assertEqual(sample["streams"]["failed_with_ttft"], 1)
        self.assertEqual(sample["streams"]["ok"], 0)


class SavedCalls(unittest.TestCase):
    def setUp(self):
        _, self.report = replay.trial(replay.functions(), ["two_fragments"])
        self.row = self.report["calls"][0]["batch"][0]

    def test_reader_does_not_change_or_disclose_capture(self):
        self.row.update(error="private-test", ok=False, itl_est_ms=None, content="private-text")
        before = deepcopy(self.report)
        stdout = io.StringIO()
        with (
            patch.object(sys, "argv", ["summary"]),
            patch.object(sys, "stdin", io.StringIO(json.dumps(before))),
            redirect_stdout(stdout),
        ):
            summary.main()
        expected = summary.summarize(self.report)
        self.assertEqual(json.loads(stdout.getvalue()), expected)
        self.assertEqual(before, self.report)
        for text in (
            "private-",
            self.row["request_id"],
            "chunk_ns",
            "server_itl",
            "measurement_valid",
            "qualified",
        ):
            self.assertNotIn(text, stdout.getvalue())

    def test_missing_and_surplus_do_not_cancel(self):
        self.report["calls"][0]["batch"].append(deepcopy(self.row))
        self.report["calls"].append({"index": 1, "controlled": False, "batch": []})
        saved = summary.summarize(self.report)["streams"]
        self.assertEqual(
            [saved[k] for k in ("expected", "returned", "missing", "extra")], [2, 2, 1, 1]
        )

    def test_keep_unknown_reason_and_reject_malformed_fields(self):
        self.row["itl_est_ms"] = None
        self.assertEqual(summary.summarize(self.report)["no_estimate"], {"unexplained": 1})
        for key, value in (
            ("ok", 1),
            ("chunks", True),
            ("completion_tokens", 0),
            ("ttft_ms", False),
            ("itl_est_ms", float("inf")),
            ("last_ns", 0),
            ("error", "contradiction"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(self.row, {key: value}),
                self.assertRaises(ValueError),
            ):
                summary.summarize(self.report)

    def test_no_header_or_partial_call_is_invented(self):
        empty = summary.summarize({"calls": [], "finished": False})
        self.assertEqual(empty["streams"]["expected"], 0)
        call = self.report["calls"][0]
        for field, value in (("index", 1), ("index", False), ("controlled", True), ("batch", None)):
            with (
                self.subTest(field=field),
                patch.dict(call, {field: value}),
                self.assertRaises(ValueError),
            ):
                summary.summarize(self.report)

    def test_failed_rows_with_and_without_first_mark(self):
        self.row.update(ok=False, error="transport", itl_est_ms=None)
        with patch.dict(self.row, ttft_ms=None), self.assertRaises(ValueError):
            summary.summarize(self.report)
        self.row.update(chunks=0, ttft_ms=None, first_ns=None, last_ns=None, chunk_ns=[])
        result = summary.summarize(self.report)
        self.assertEqual(result["streams"]["ttft_present"], 0)
        self.assertEqual(result["no_estimate"], {"failed_stream": 1})

    def test_complete_order_and_both_pair_positions(self):
        self.report["finished"] = True
        with self.assertRaises(ValueError):
            summary.summarize(self.report)
        self.report["calls"] = [
            {
                "index": i,
                "controlled": 4 <= i <= 6,
                "batch": [deepcopy(self.row) for _ in range(size)],
            }
            for i, size in enumerate((1, 1, 1, 2, 1, 1, 2, 1))
        ]
        result = summary.summarize(self.report)
        self.assertEqual(result["streams"]["expected"], 10)
        self.assertEqual(result["streams"]["ok"], 10)
        self.assertEqual([x["index"] for x in result["by_call"] if x["expected"] == 2], [3, 6])
        self.report["calls"][6]["batch"].pop()
        with self.assertRaises(ValueError):
            summary.summarize(self.report)

    def test_cli_rejects_duplicate_fields_without_echo(self):
        stderr = io.StringIO()
        with (
            patch.object(sys, "argv", ["summary"]),
            patch.object(
                sys, "stdin", io.StringIO('{"calls":"private-test","calls":[],"finished":false}')
            ),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as failure,
        ):
            summary.main()
        self.assertEqual(failure.exception.code, 2)
        self.assertNotIn("private-test", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
