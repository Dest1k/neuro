"""Synthetic client-impact comparisons. No network, content capture or GPU."""
import io
import itertools
import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import bench_vllm_residual as bench
import client_impact as impact

MS = 1_000_000
DONE = b"data: [DONE]\n\n"


def sse(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


def delta(**fields):
    return sse(dict(choices=[dict(index=0, delta=fields)]))


def usage(tokens):
    return sse(dict(choices=[], usage=dict(prompt_tokens=5, completion_tokens=tokens)))


def row(*, start=1_000_000_000, stamps=(100 * MS, 200 * MS), tail=100 * MS,
        tokens=10, reasoning=None, content="first", finish="stop"):
    marks = [start + stamp for stamp in stamps]
    done = marks[-1] + tail
    content_mark = marks[0] if content == "first" else (
        None if content is None else start + content
    )
    return {
        "ok": True,
        "error": None,
        "start_ns": start,
        "first_ns": marks[0],
        "last_ns": marks[-1],
        "done_ns": done,
        "chunks": len(marks),
        "chunk_ns": marks,
        "completion_tokens": tokens,
        "finish_reason": finish,
        "reasoning_first_ns": None if reasoning is None else start + reasoning,
        "content_first_ns": content_mark,
    }


def failed(stamps=()):
    start = 1_000_000_000
    marks = [start + stamp for stamp in stamps]
    return {
        "ok": False,
        "error": "truncated",
        "start_ns": start,
        "first_ns": marks[0] if marks else None,
        "last_ns": marks[-1] if marks else None,
        "done_ns": start + 300 * MS,
        "chunks": len(marks),
        "chunk_ns": marks,
        "completion_tokens": None,
        "finish_reason": None,
        "reasoning_first_ns": None,
        "content_first_ns": marks[0] if marks else None,
    }


def consume(body):
    clock = itertools.count(1_000_000_000, MS)
    result = {
        "finish_reason": None,
        "completion_tokens": None,
        "prompt_tokens": None,
        "reasoning_chunks": 0,
        "content_chunks": 0,
        "reasoning_first_ns": None,
        "content_first_ns": None,
        "done_ns": None,
    }
    stamps = []
    signal = threading.Event()
    with patch.object(bench.time, "perf_counter_ns", side_effect=lambda: next(clock)):
        bench._consume(io.BytesIO(body), 10_000_000_000, result, stamps, 64, signal)
    return result, stamps, signal


class ReaderTests(unittest.TestCase):
    def test_empty_reasoning_content_stop_and_coalesced_fields(self):
        body = (
            delta(role="assistant", content="")
            + delta(content=" ")
            + delta(reasoning="x")
            + delta(content="")
            + delta(reasoning="x", content="x")
            + delta(content=" ")
            + sse(dict(choices=[dict(index=0, delta={}, finish_reason="stop")]))
            + usage(12)
            + DONE
        )
        result, stamps, signal = consume(body)
        self.assertEqual(len(stamps), 3)
        self.assertEqual(result["reasoning_first_ns"], stamps[0])
        self.assertEqual(result["content_first_ns"], stamps[1])
        self.assertEqual((result["reasoning_chunks"], result["content_chunks"]), (2, 2))
        self.assertEqual(result["completion_tokens"], 12)
        self.assertEqual(result["finish_reason"], "stop")
        self.assertGreater(result["done_ns"], stamps[-1])
        self.assertTrue(signal.is_set())
        self.assertEqual(len(set(stamps)), len(stamps))

    def test_channel_mark_can_be_whitespace_after_other_channel(self):
        body = delta(reasoning="x") + delta(content=" ") + delta(content="x") + usage(3) + DONE
        result, stamps, signal = consume(body)
        self.assertEqual(result["reasoning_first_ns"], stamps[0])
        self.assertEqual(result["content_first_ns"], stamps[1])
        self.assertNotEqual(result["content_first_ns"], stamps[2])
        item = row(stamps=(100 * MS, 150 * MS, 200 * MS), reasoning=100 * MS, content=150 * MS)
        summary = impact.compare({"pairs": [{"control": [item], "yield": [item]}]})
        self.assertEqual(summary["control"]["metrics"]["content_reader_first_worst_ms"]["median"], 150)
        self.assertTrue(signal.is_set())

    def test_only_empty_output_never_signals(self):
        body = delta(role="assistant", content="") + delta(content=" ") + usage(1) + DONE
        result = {
            "finish_reason": None,
            "completion_tokens": None,
            "prompt_tokens": None,
            "reasoning_chunks": 0,
            "content_chunks": 0,
            "reasoning_first_ns": None,
            "content_first_ns": None,
            "done_ns": None,
        }
        with self.assertRaisesRegex(bench._Failure, "no_output"):
            consume(body)

    def test_truncation_retains_prior_mark_but_not_delivery(self):
        with self.assertRaisesRegex(bench._Failure, "truncated"):
            consume(delta(content="x"))
        summary = impact.compare({"pairs": [{"control": [failed([100 * MS])], "yield": [row()]}]})
        self.assertEqual(summary["control"]["streams"]["failed_after_output"], 1)
        self.assertIsNone(summary["control"]["metrics"]["elapsed_worst_ms"])
        self.assertIsNone(summary["paired_delta"]["elapsed_worst_ms"])


class ComparisonTests(unittest.TestCase):
    def test_paired_concurrent_batches_and_client_not_server_metrics(self):
        control = [row(), row(start=1_020_000_000)]
        yielded = [
            row(stamps=(200 * MS, 400 * MS), tail=100 * MS),
            row(start=1_020_000_000, stamps=(200 * MS, 400 * MS), tail=100 * MS),
        ]
        result = impact.compare({"pairs": [{"control": control, "yield": yielded}]})
        left, right = result["control"], result["yield"]
        self.assertEqual(left["metrics"]["first_output_worst_ms"]["median"], 100)
        self.assertEqual(right["metrics"]["first_output_worst_ms"]["median"], 200)
        self.assertEqual(left["metrics"]["client_gap_max_ms"]["median"], 100)
        self.assertEqual(right["metrics"]["client_gap_max_ms"]["median"], 200)
        self.assertEqual(left["metrics"]["elapsed_worst_ms"]["median"], 300)
        self.assertEqual(right["metrics"]["elapsed_worst_ms"]["median"], 500)
        self.assertEqual(left["metrics"]["aggregate_tokens_per_second"]["median"], 62.5)
        self.assertAlmostEqual(right["metrics"]["aggregate_tokens_per_second"]["median"], 20 / .52)
        self.assertEqual(result["paired_delta"]["first_output_worst_ms"]["median"], 100)
        self.assertEqual(result["paired_delta"]["client_gap_max_ms"]["median"], 100)
        self.assertEqual(result["paired_delta"]["client_tail_worst_ms"]["median"], 0)
        rendered = json.dumps(result)
        self.assertNotIn("itl_est", rendered)
        self.assertNotIn("server_itl_ms", rendered)

    def test_reasoning_and_content_first_are_distinct(self):
        item = row(stamps=(50 * MS, 100 * MS, 250 * MS), reasoning=50 * MS, content=100 * MS)
        result = impact.compare({"pairs": [{"control": [item], "yield": [item]}]})
        metrics = result["control"]["metrics"]
        self.assertEqual(metrics["first_output_worst_ms"]["median"], 50)
        self.assertEqual(metrics["reasoning_reader_first_worst_ms"]["median"], 50)
        self.assertEqual(metrics["content_reader_first_worst_ms"]["median"], 100)
        self.assertEqual(result["paired_delta"]["content_reader_first_worst_ms"]["median"], 0)

    def test_missing_failure_and_single_fragment_are_not_zero(self):
        result = impact.compare({"pairs": [{
            "control": [None, failed(), failed([100 * MS])],
            "yield": [row(), row(), row()],
        }]})
        counts = result["control"]["streams"]
        self.assertEqual(
            [counts[key] for key in ("expected", "returned", "missing", "failed_before_output", "failed_after_output")],
            [3, 2, 1, 1, 1],
        )
        self.assertEqual(result["yield"]["streams"]["ok"], 3)
        for metric in ("first_output_worst_ms", "client_gap_max_ms", "elapsed_worst_ms"):
            self.assertIsNone(result["control"]["metrics"][metric])
            self.assertIsNone(result["paired_delta"][metric])
        single = impact.compare({"pairs": [{"control": [row(stamps=(100 * MS,), tokens=12)], "yield": [row()]}]})
        self.assertIsNone(single["control"]["metrics"]["client_gap_max_ms"])

    def test_failed_first_output_remains_visible_without_success_elapsed(self):
        result = impact.compare({"pairs": [{"control": [failed([125 * MS])], "yield": [row()]}]})
        metrics = result["control"]["metrics"]
        self.assertEqual(metrics["first_output_worst_ms"]["median"], 125)
        self.assertEqual(metrics["content_reader_first_worst_ms"]["median"], 125)
        self.assertIsNone(metrics["elapsed_worst_ms"])
        self.assertEqual(result["control"]["streams"]["ok"], 0)

    def test_request_ingress_precedes_http_start(self):
        item = row()
        item["request_in_ns"] = item["start_ns"] - 50 * MS
        result = impact.compare({"pairs": [{"control": [item], "yield": [item]}]})
        metrics = result["control"]["metrics"]
        self.assertEqual(metrics["first_output_worst_ms"]["median"], 150)
        self.assertEqual(metrics["content_reader_first_worst_ms"]["median"], 150)
        self.assertEqual(metrics["elapsed_worst_ms"]["median"], 350)
        self.assertAlmostEqual(metrics["aggregate_tokens_per_second"]["median"], 10 / .35)
        with self.assertRaises(ValueError):
            impact.compare({"pairs": [{
                "control": [dict(item, request_in_ns=item["start_ns"] + 1)],
                "yield": [item],
            }]})

    def test_uncorrelated_success_marks_finish_unreported(self):
        result = impact.compare({"pairs": [{"control": [row(finish=None)], "yield": [row()]}]})
        self.assertEqual(result["control"]["streams"]["finish_unreported"], 1)
        self.assertEqual(result["control"]["streams"]["ok"], 1)
        self.assertEqual(result["control"]["metrics"]["elapsed_worst_ms"]["median"], 300)

    def test_partial_pair_coverage_has_explicit_denominator(self):
        complete = row()
        slower = row(stamps=(150 * MS, 250 * MS))
        result = impact.compare({"pairs": [
            {"control": [complete], "yield": [slower]},
            {"control": [failed()], "yield": [slower]},
        ]})
        self.assertEqual(result["control"]["streams"]["expected"], 2)
        self.assertEqual(result["control"]["streams"]["failed_before_output"], 1)
        metric = result["control"]["metrics"]["first_output_worst_ms"]
        delta = result["paired_delta"]["first_output_worst_ms"]
        self.assertEqual((metric["n"], metric["median"]), (1, 100))
        self.assertEqual((delta["n"], delta["median"]), (1, 50))
        gap = result["paired_delta"]["client_gap_max_ms"]
        self.assertEqual((gap["n"], gap["median"]), (1, 0))

    def test_actual_early_invalid_config_is_counted_not_rejected(self):
        early = bench.run_once("http://127.0.0.1:0", "synthetic-model")
        self.assertEqual(early["error"], "invalid_config")
        self.assertNotIn("chunk_ns", early)
        result = impact.compare({"pairs": [{"control": [early], "yield": [row()]}]})
        self.assertEqual(result["control"]["streams"]["failed_before_output"], 1)
        self.assertIsNone(result["control"]["metrics"]["first_output_worst_ms"])

    def test_output_never_copies_ids_content_errors_or_raw_marks(self):
        item = row()
        item.update(request_id="private-attempt", content="private-text", private_marker="private-marker")
        result = impact.compare({"pairs": [{"control": [item], "yield": [item]}]})
        rendered = json.dumps(result)
        for text in ("private-attempt", "private-text", "private-marker", "request_id", "chunk_ns", "itl_est"):
            self.assertNotIn(text, rendered)

    def test_inconsistent_inputs_rejected(self):
        valid = row()
        broken = [
            dict(valid, chunk_ns=list(reversed(valid["chunk_ns"]))),
            dict(valid, first_ns=valid["start_ns"]),
            dict(valid, ok=False),
            dict(valid, done_ns=valid["last_ns"] - 1),
            dict(valid, content_first_ns=valid["last_ns"] + 1),
        ]
        for item in broken:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    impact.compare({"pairs": [{"control": [item], "yield": [valid]}]})
        with self.assertRaises(ValueError):
            impact.compare({"pairs": [{"control": [valid], "yield": [valid, valid]}]})
        with self.assertRaises(ValueError):
            impact.compare({"pairs": [{"control": [valid], "unexpected": []}]})

    def test_real_cli_and_duplicate_field_rejection(self):
        report = {"pairs": [{"control": [row()], "yield": [row()]}]}
        command = [sys.executable, "-IBS", str(ROOT / "tools/client_impact.py")]
        completed = subprocess.run(command, input=json.dumps(report), text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(completed.stdout), impact.compare(report))
        self.assertEqual(completed.stderr, "")
        duplicate = '{"pairs":"private","pairs":[]}'
        rejected = subprocess.run(command, input=duplicate, text=True, capture_output=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertNotIn("private", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
