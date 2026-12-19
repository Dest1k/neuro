"""Count client observations from a saved fleet result, including an unfinished prefix.

Read result.json on stdin. No request IDs, content, timestamps or raw errors are
copied out. This diagnostic never supplies measurements or a qualification verdict.
"""

import argparse
import json
import math
import sys
from collections import Counter

# run_window order, including warm-up and post-check. Only saved calls contribute.
BATCH_SIZES = (1, 1, 1, 2, 1, 1, 2, 1)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate key")
    return result


def _present(value):
    if value is None:
        return False
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid metric")
    return True


def _count_stream(row, totals, missing):
    if not isinstance(row, dict) or type(row.get("ok")) is not bool:
        raise ValueError("invalid stream")
    ok = row["ok"]
    if ok != (row["error"] is None):
        raise ValueError("inconsistent status")
    chunks = row["chunks"]
    if type(chunks) is not int or chunks < 0:
        raise ValueError("invalid chunk count")
    ttft = _present(row["ttft_ms"])
    estimate = _present(row["itl_est_ms"])
    first, last = row["first_ns"], row["last_ns"]
    if ttft != bool(chunks) or (not chunks and (first is not None or last is not None)):
        raise ValueError("inconsistent TTFT")
    if chunks and (
        type(first) is not int
        or type(last) is not int
        or not 0 <= first <= last
        or (chunks == 1 and last != first)
    ):
        raise ValueError("inconsistent marks")
    totals["returned"] += 1
    totals["ok"] += ok
    totals["ttft_present"] += ttft
    totals["ok_with_ttft"] += ok and ttft
    totals["failed_with_ttft"] += not ok and ttft
    totals["ok_single_chunk"] += ok and chunks == 1
    totals["itl_est_present"] += estimate
    if not ok:
        if estimate:
            raise ValueError("estimate on failed stream")
        missing["failed_stream"] += 1
        return

    count = row["completion_tokens"]
    if type(count) is not int or count < 1 or chunks < 1:
        raise ValueError("inconsistent stream")
    if estimate:
        if not row["itl_est_ms"] or count == 1 or first == last:
            raise ValueError("inconsistent estimate")
    elif count == 1:
        missing["one_token"] += 1
    elif chunks == 1:
        missing["one_chunk"] += 1
    elif first == last:
        missing["coincident_marks"] += 1
    else:
        missing["unexplained"] += 1


def summarize(report):
    """Describe observations only. Do not silently drop unreturned or extra rows."""
    if not isinstance(report, dict) or type(report.get("finished")) is not bool:
        raise ValueError("invalid report")
    calls = report["calls"]
    if not isinstance(calls, list) or len(calls) > len(BATCH_SIZES):
        raise ValueError("invalid prefix")
    totals = Counter(
        expected=0,
        returned=0,
        missing=0,
        extra=0,
        ok=0,
        ttft_present=0,
        ok_with_ttft=0,
        failed_with_ttft=0,
        ok_single_chunk=0,
        itl_est_present=0,
    )
    missing = Counter()
    by_call = []
    for i, call in enumerate(calls):
        if (
            not isinstance(call, dict)
            or type(call.get("index")) is not int
            or call["index"] != i
            or call["controlled"] is not (4 <= i <= 6)
            or not isinstance(call["batch"], list)
        ):
            raise ValueError("invalid call")
        size = BATCH_SIZES[i]
        batch = Counter(expected=size, returned=0, ok=0, ttft_present=0, itl_est_present=0)
        batch["missing"] = max(0, size - len(call["batch"]))
        batch["extra"] = max(0, len(call["batch"]) - size)
        reasons = Counter()
        for row in call["batch"]:
            _count_stream(row, batch, reasons)
        totals.update(batch)
        missing.update(reasons)
        by_call.append(
            {
                "index": i,
                "expected": size,
                "returned": batch["returned"],
                "ok": batch["ok"],
                "ttft_present": batch["ttft_present"],
                "itl_est_present": batch["itl_est_present"],
                "no_estimate": dict(reasons),
            }
        )
    if report["finished"] and (
        len(calls) != len(BATCH_SIZES) or totals["missing"] or totals["extra"]
    ):
        raise ValueError("incomplete finished window")
    return {
        "reported_finished": report["finished"],
        "saved_calls": len(calls),
        "by_call": by_call,
        "streams": dict(totals),
        "no_estimate": dict(missing),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        report = json.load(sys.stdin, object_pairs_hook=_unique)
        summary = summarize(report)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        parser.error("unreadable or inconsistent fleet result")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
