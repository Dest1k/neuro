#!/usr/bin/env python3
"""Privacy-safe control/yield summaries for existing run_once stream records.

Input is {"pairs": [{"control": [row, ...], "yield": [row, ...]}, ...]}.
Each arm is one concurrent batch. A null row is an unreturned attempt. All
batch metrics require complete coverage; missing measurements are never zero.
Client SSE gaps are not server token ITL. No content or attempt IDs are copied.
"""

import argparse
import json
import math
import statistics
import sys

METRICS = (
    "first_output_worst_ms",
    "reasoning_reader_first_worst_ms",
    "content_reader_first_worst_ms",
    "client_gap_max_ms",
    "client_tail_worst_ms",
    "elapsed_worst_ms",
    "aggregate_tokens_per_second",
)


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate field")
    return row


def _integer(value):
    return type(value) is int and 0 <= value < 2**64


def _row(row):
    if row is None:
        return None
    if not isinstance(row, dict) or type(row.get("ok")) is not bool:
        raise ValueError("invalid stream")
    ok = row["ok"]
    error = row.get("error")
    if ok != (error is None) or (not ok and not isinstance(error, str)):
        raise ValueError("inconsistent outcome")
    start, first, last, done = (row.get(k + "_ns") for k in ("start", "first", "last", "done"))
    chunks = row.get("chunks")
    stamps = row.get("chunk_ns", [])
    if type(chunks) is not int or chunks < 0 or not isinstance(stamps, list) or len(stamps) != chunks:
        raise ValueError("invalid chunk series")
    if any(not _integer(stamp) for stamp in stamps) or any(a > b for a, b in zip(stamps, stamps[1:])):
        raise ValueError("nonmonotonic chunk series")
    if chunks == 0:
        if first is not None or last is not None:
            raise ValueError("marks without chunks")
    elif first != stamps[0] or last != stamps[-1]:
        raise ValueError("chunk boundary mismatch")
    if start is None:
        if ok or chunks or done is not None:
            raise ValueError("missing request start")
    elif not _integer(start):
        raise ValueError("invalid request start")
    if "request_in_ns" in row and not _integer(row["request_in_ns"]):
        raise ValueError("invalid request ingress")
    origin = row.get("request_in_ns", start)
    if origin is not None and start is not None and origin > start:
        raise ValueError("request ingress follows HTTP start")
    for value in (first, last, done):
        if value is not None and (not _integer(value) or start is None or value < start):
            raise ValueError("invalid stream mark")
    if last is not None and done is not None and done < last:
        raise ValueError("completion precedes output")
    channels = {}
    for name in ("reasoning", "content"):
        value = row.get(name + "_first_ns")
        if value is not None and (
            not _integer(value) or first is None or not first <= value <= last
        ):
            raise ValueError("invalid channel mark")
        channels[name] = value
    tokens = row.get("completion_tokens")
    finish = row.get("finish_reason")
    if finish not in (None, "stop", "length"):
        raise ValueError("invalid finish")
    if ok and (
        first is None or done is None or type(tokens) is not int or tokens < 1
    ):
        raise ValueError("incomplete successful stream")
    if tokens is not None and (type(tokens) is not int or tokens < 0):
        raise ValueError("invalid usage")
    return {
        "ok": ok,
        "start": start,
        "origin": origin,
        "first": first,
        "last": last,
        "done": done,
        "chunks": stamps,
        "tokens": tokens,
        "finish": finish,
        **channels,
    }


def _distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in ordered):
        raise ValueError("invalid metric")
    return {
        "n": len(ordered),
        "min": min(ordered),
        "median": statistics.median(ordered),
        "p95": ordered[(len(ordered) * 95 - 1) // 100],
        "max": max(ordered),
    }


def _batch(rows):
    expected = len(rows)
    if not 1 <= expected <= 64:
        raise ValueError("invalid batch size")
    parsed = [_row(row) for row in rows]
    counts = {
        "expected": expected,
        "returned": sum(row is not None for row in parsed),
        "ok": sum(row is not None and row["ok"] for row in parsed),
        "missing": sum(row is None for row in parsed),
        "failed_before_output": 0,
        "failed_after_output": 0,
        "finish_stop": 0,
        "finish_length": 0,
        "finish_unreported": 0,
    }
    for row in parsed:
        if row is None:
            continue
        if not row["ok"]:
            counts["failed_after_output" if row["first"] is not None else "failed_before_output"] += 1
        else:
            counts["finish_" + (row["finish"] or "unreported")] += 1
    returned = [row for row in parsed if row is not None]
    successful = [row for row in returned if row["ok"]]
    result = dict.fromkeys(METRICS)
    if len(returned) == expected and all(row["first"] is not None for row in returned):
        result["first_output_worst_ms"] = max(row["first"] - row["origin"] for row in returned) / 1e6
    for channel, metric in (
        ("reasoning", "reasoning_reader_first_worst_ms"),
        ("content", "content_reader_first_worst_ms"),
    ):
        if len(returned) == expected and all(row[channel] is not None for row in returned):
            result[metric] = max(row[channel] - row["origin"] for row in returned) / 1e6
    if len(returned) == expected and all(len(row["chunks"]) >= 2 for row in returned):
        result["client_gap_max_ms"] = max(
            b - a for row in returned for a, b in zip(row["chunks"], row["chunks"][1:])
        ) / 1e6
    if len(successful) == expected:
        result["client_tail_worst_ms"] = max(row["done"] - row["last"] for row in successful) / 1e6
        result["elapsed_worst_ms"] = max(row["done"] - row["origin"] for row in successful) / 1e6
        union = max(row["done"] for row in successful) - min(row["origin"] for row in successful)
        if union > 0:
            result["aggregate_tokens_per_second"] = sum(row["tokens"] for row in successful) * 1e9 / union
    return {"counts": counts, "metrics": result}


def compare(report):
    if not isinstance(report, dict) or set(report) != {"pairs"}:
        raise ValueError("invalid comparison")
    pairs = report["pairs"]
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 1024:
        raise ValueError("invalid pair count")
    batches = {"control": [], "yield": []}
    deltas = {metric: [] for metric in METRICS}
    for pair in pairs:
        if not isinstance(pair, dict) or set(pair) != {"control", "yield"}:
            raise ValueError("invalid pair")
        arms = {}
        for name in ("control", "yield"):
            rows = pair[name]
            if not isinstance(rows, list):
                raise ValueError("invalid arm")
            arms[name] = _batch(rows)
            batches[name].append(arms[name])
        if arms["control"]["counts"]["expected"] != arms["yield"]["counts"]["expected"]:
            raise ValueError("asymmetric batch shape")
        for metric in METRICS:
            left = arms["control"]["metrics"][metric]
            right = arms["yield"]["metrics"][metric]
            if left is not None and right is not None:
                deltas[metric].append(right - left)
    result = {"schema": "neuro.client_impact.v1"}
    for name, rows in batches.items():
        counts = {}
        for key in rows[0]["counts"]:
            counts[key] = sum(row["counts"][key] for row in rows)
        result[name] = {
            "batches": len(rows),
            "streams": counts,
            "metrics": {
                metric: _distribution([row["metrics"][metric] for row in rows if row["metrics"][metric] is not None])
                for metric in METRICS
            },
        }
    result["paired_delta"] = {metric: _distribution(values) for metric, values in deltas.items()}
    result["semantics"] = {
        "client_gap": "sse_release_cadence_not_server_token_itl",
        "aggregate_rate": "completed_tokens_over_batch_union_wall_time",
        "missing_metric": "insufficient_coverage_not_zero",
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        report = json.load(sys.stdin, object_pairs_hook=_unique)
        result = compare(report)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        parser.error("unreadable or inconsistent comparison")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
