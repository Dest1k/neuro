"""Replay a single open-gateway observation. Offline only. No permit output."""

import json
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRACE = HERE.parents[3] / "docs" / "gb202-demand18-20261221.json"
check = runpy.run_path(str(HERE / "gateway_witness3.py"))["check"]


def require(ok, label):
    if not ok:
        raise ValueError(label)


def gateway(rows):
    # The operator checked the real identities before removing them. The
    # stand-ins below only allow reuse of the open snapshot schema on deltas.
    previous = 0
    for name in ("initial", "base", "before", "accepted", "delivered", "end_gate", "after"):
        values = rows[name].copy()
        begin, end = values.pop("begin"), values.pop("end")
        row = dict(values, pid=42, generation="e" * 32)
        check(row, 42, "e" * 32, begin, end)
        require(previous < begin and end - begin < 50_000_000, "snapshot order")
        previous = end
        require(row["interval"] is None and row["revision"] == 0, "access changed")
        require(row["pending"] == row["unknown"] == row["refused"] == 0, "uncertain delivery")
        if name in ("initial", "base", "before"):
            expected = (0, 0, 0)
        elif name == "accepted":
            expected = (1, 0, 1)
        else:
            expected = (1, 1, 0)
        require((row["admitted"], row["completed"], row["active"]) == expected, name)


def replay(trace):
    gateway(trace["gateway"])
    for field in ("process", "group", "end_stock", "sampler_done"):
        require(trace["identity"][field] is True, field)
    response = trace["client"]
    require(response["ok"] is True and response["digest_match"] is True, "response")
    require((response["http_status"], response["prompt_tokens"],
             response["completion_tokens"]) == (200, 371, 64), "control payload")
    m = trace["client_ns"]
    last = 0
    for key in ("interim", "body", "sent", "headers", "first", "done", "eof", "finish_client"):
        require(type(m[key]) is int and last < m[key], "client order")
        last = m[key]
    require(m["body"] < 3_000_000_000, "client budget")
    for key, frozen in (("pre", 0), ("post", 1), ("final", 0)):
        s = trace["engine"][key]
        for field in ("ok", "complete", "same_group", "same_generation"):
            require(s[field] is True, field)
        require(s["busy"] is False and s["paused"] is False, "engine busy")
        require(s["counts"] == [0, 0, 0], "coordinator")
        for field in ("active", "queued", "unknown", "clients"):
            require(type(s[field]) is int and s[field] == 0, field)
        require(s["frozen"] == frozen and s["group"] == [1, frozen, frozen], key)

    # Offset of the beginning of each read. These are observations, not
    # timestamps of kernel transitions or of completion of pending GPU work.
    require(trace["group_columns"] == ["offset_ns", "populated", "freeze", "frozen"], "columns")
    samples = trace["samples"]
    require(len(samples) == 175, "incomplete series")
    edges = []
    previous = None
    gaps = []
    for row in samples:
        at, populated, requested, frozen = row
        require(all(type(x) is int for x in row), "sample type")
        require(populated == 1 and requested == frozen and frozen in (0, 1), "group")
        if previous is not None:
            require(at > previous[0], "sample order")
            gaps.append(at - previous[0])
            if previous[-1] != frozen:
                edges.append((previous[0], at))
        previous = row
    require(samples[0][0] < 0 and samples[0][-1] == samples[-1][-1] == 0, "baseline")
    require(len(edges) == 2, "not one freeze and thaw")
    (lo, hi), (held, free) = edges
    require(m["body"] < lo < hi < m["done"] < m["eof"] < held < free, "sample coverage")
    return {
        "interim_to_body_ns": m["body"] - m["interim"],
        "body_to_first_ns": m["first"] - m["body"],
        "body_to_done_ns": m["done"] - m["body"],
        "body_to_eof_ns": m["eof"] - m["body"],
        "freeze_samples_from_first_ns": [lo - m["first"], hi - m["first"]],
        "thaw_samples_from_eof_ns": [held - m["eof"], free - m["eof"]],
        "max_sample_spacing_ns": max(gaps),
    }


if __name__ == "__main__":
    print(json.dumps(replay(json.loads(TRACE.read_text())), indent=2))
