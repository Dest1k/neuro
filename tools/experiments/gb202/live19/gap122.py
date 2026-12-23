"""Decompose two closed concurrent-client windows without mixing clock domains."""

import json
from pathlib import Path
import sys


def _delta(a, b):
    if type(a) is list and type(b) is list:
        if len(a) != len(b):
            raise ValueError("different client counts")
        return dict(a=a, b=b, delta=[y - x for x, y in zip(a, b)])
    return dict(a=a, b=b, delta=b - a)


def _validated(record):
    clients = record["client_ns"]
    marks = record["parallel"]["marks_ns"]
    if len(clients) != 2 or len(marks) != 2:
        raise ValueError("expected two clients")
    for client in clients:
        for key in ("content_first", "content_last"):
            if type(client[key]) is not int:
                raise ValueError("invalid client timestamp")
    for mark in marks:
        for key in ("start", "body", "content_first"):
            if type(mark[key]) is not int:
                raise ValueError("invalid common timestamp")
    engine = record["engine"]
    seconds = engine["seconds"]
    for key in ("request_prefill_time", "request_decode_time",
                "time_to_first_token", "e2e_request_latency"):
        if type(seconds[key]) not in (int, float):
            raise ValueError("invalid engine duration")
    if type(engine["decode_intervals_per_second"]) not in (int, float):
        raise ValueError("invalid decode rate")
    return clients, marks, engine


def decompose(a_record, b_record):
    a_clients, a_marks, a_engine = _validated(a_record)
    b_clients, b_marks, b_engine = _validated(b_record)
    result = {
        "second_start_ns": _delta(a_marks[1]["start"], b_marks[1]["start"]),
        "second_body_gap_ns": _delta(
            a_marks[1]["body"] - a_marks[0]["body"],
            b_marks[1]["body"] - b_marks[0]["body"]),
        "first_after_second_body_ns": _delta(
            a_marks[0]["content_first"] - a_marks[1]["body"],
            b_marks[0]["content_first"] - b_marks[1]["body"]),
        "common_second_content_first_ns": _delta(
            a_marks[1]["content_first"], b_marks[1]["content_first"]),
    }
    result["client_content_first_ns"] = _delta(
        [row["content_first"] for row in a_clients],
        [row["content_first"] for row in b_clients])
    result["client_first_to_last_ns"] = _delta(
        [row["content_last"] - row["content_first"] for row in a_clients],
        [row["content_last"] - row["content_first"] for row in b_clients])
    for output, key in (("engine_prefill_ms", "request_prefill_time"),
                        ("engine_decode_ms", "request_decode_time"),
                        ("engine_ttft_ms", "time_to_first_token"),
                        ("engine_e2e_ms", "e2e_request_latency")):
        result[output] = _delta(a_engine["seconds"][key] * 1000,
                                b_engine["seconds"][key] * 1000)
    result["decode_intervals_per_second"] = _delta(
        a_engine["decode_intervals_per_second"],
        b_engine["decode_intervals_per_second"])
    return result


def load(path):
    return json.loads(Path(path).read_bytes())


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: gap122.py A-measurements.json B-measurements.json")
    print(json.dumps(decompose(load(sys.argv[1]), load(sys.argv[2])),
                     sort_keys=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
