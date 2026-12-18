"""Offline inspection of single-sequence Chat Completions. Never produces ITL."""
import argparse
import io
import json
import math
from pathlib import Path
import sys

if __package__:
    from . import bench_vllm_residual as wire
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bench_vllm_residual as wire


def _check(ok):
    if not ok:
        raise ValueError("invalid capture")


def _count(value):
    _check(type(value) is int and 0 <= value < 2**31)
    return value


def _load(payload):
    def invalid_number(_):
        raise ValueError("nonfinite")

    row = json.loads(payload.decode("utf-8"), object_pairs_hook=wire._unique_fields,
                     parse_constant=invalid_number)
    _check(isinstance(row, dict) and row.get("error") is None)
    _check(isinstance(row.get("id"), str) and row["id"].strip())
    return row


def _choice(row, stream):
    choice, = row["choices"]
    _check(isinstance(choice, dict) and _count(choice["index"]) == 0)
    _check(isinstance(choice["delta" if stream else "message"], dict))
    reason = choice.get("finish_reason")
    _check(reason in (None, "stop", "length"))
    return reason


def _stream(body):
    """Reuse the benchmark framing without timing the replay or making requests."""
    src = io.BytesIO(body)
    request_id = finish = final = None
    previous_usage = None
    for payload, _ in wire._events(src, math.inf):
        if payload.strip() == b"[DONE]":
            _check(finish and not src.read().strip())
            _check(previous_usage is None or final is not None)
            return final
        row = _load(payload)
        if request_id is None:
            request_id = row["id"]
        _check(request_id == row["id"] and final is None)
        usage = row.get("usage")
        if usage is not None:
            current = _count(usage["completion_tokens"])
            _check(previous_usage is None or current >= previous_usage)
            previous_usage = current
        if row["choices"] == []:
            _check(finish and isinstance(row.get("usage"), dict))
            final = row
        else:
            _check(not finish and row.get("metrics") is None)
            finish = _choice(row, True)
    raise ValueError("incomplete stream")


def _counts(spec):
    """Validate the installed RequestSpecDecodeMetrics.to_dict() contract."""
    k = _count(spec["num_spec_tokens"])
    hist = spec["acceptance_histogram"]
    _check(k > 0 and type(hist) is list and len(hist) == k + 1)
    steps = _count(spec["num_spec_steps"])
    accepted = _count(spec["num_accepted_draft_tokens"])
    drafted = _count(spec["num_draft_tokens"])
    _check(sum(map(_count, hist)) == steps and accepted <= drafted <= steps * k)
    _check(sum(i * n for i, n in enumerate(hist)) == accepted)
    for field, value in (("mean_acceptance_length", 1 + accepted / steps if steps else 1),
                         ("draft_acceptance_rate", accepted / drafted if drafted else 0)):
        _check(type(spec[field]) in (int, float) and math.isclose(spec[field], value))
    result = dict(steps=steps, accepted=accepted, drafted=drafted, k=k)
    fields = ("per_step_accepted", "per_step_drafted")
    if all(spec.get(key) is None for key in fields):
        return dict(result, state="summary" if steps else "no_steps")
    a, d = (spec[key] for key in fields)
    _check(type(a) is list and type(d) is list and len(a) == len(d) == steps > 0)
    actual = [0] * len(hist)
    for kept, proposed in zip(a, d):
        _check(_count(kept) <= _count(proposed) <= k)
        actual[kept] += 1
    _check(actual == hist and sum(d) == drafted)
    return dict(result, state="detailed", per_step_accepted=a, per_step_drafted=d)


def inspect_capture(body, *, stream, http_status):
    """Classify a bounded, complete body. Return counts only, never IDs or text."""
    try:
        _check(type(body) is bytes and 0 < len(body) <= wire.MAX_BYTES)
        _check(type(http_status) is int and http_status == 200 and type(stream) is bool)
        row = _stream(body) if stream else _load(body)
        if not stream:
            _check(_choice(row, False))
        if row is None:
            return dict(state="no_usage")
        completion = _count(row["usage"]["completion_tokens"])
        metrics = row.get("metrics")
        _check(metrics is None or type(metrics) is dict)
        spec = (metrics or {}).get("speculative_decoding")
        stats = dict(state="missing") if spec is None else _counts(spec)
        return dict(stats, completion_tokens=completion)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, wire._Failure):
        return dict(state="invalid")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", required=True, choices=["sse", "json"])
    parser.add_argument("--http-status", required=True, type=int)
    args = parser.parse_args()
    report = inspect_capture(sys.stdin.buffer.read(wire.MAX_BYTES + 1),
                             stream=args.format == "sse", http_status=args.http_status)
    print(json.dumps(report))
    sys.exit(1 if report["state"] == "invalid" else 0)
