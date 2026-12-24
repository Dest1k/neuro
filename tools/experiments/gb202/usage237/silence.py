# SPDX-License-Identifier: MIT
"""Per-stream time without a text update, from previously recorded SSE arrivals."""
import json
from pathlib import Path
import sys


def require(ok):
    if not ok:
        raise ValueError("invalid delivery evidence")


def silence(gaps_ns, threshold_ns):
    """Measure time later than threshold after an update, up to the next update."""
    require(type(threshold_ns) is int and threshold_ns >= 0)
    require(gaps_ns and all(type(g) is int and g >= 0 for g in gaps_ns))
    span = sum(gaps_ns)
    excess = sum(max(g - threshold_ns, 0) for g in gaps_ns)
    return dict(excess_ns=excess, fraction=excess / span if span else None,
                longest_ns=max(gaps_ns), after_event=gaps_ns.index(max(gaps_ns)) + 1)


def extract(root, *, expected_cache=(256, 256)):
    def read(name):
        return json.loads((root / (name + ".json")).read_bytes())

    close, measurements = read("closed"), read("measurements")
    require(close["spent"] and close["service_verified"] and measurements["return_ok"])
    require(close["operation"] == measurements["operation"] and measurements["success"])
    require(measurements["delivery"] == 2 and not measurements["delivery_unknown"])
    require(type(expected_cache) in (tuple, list) and len(expected_cache) == 2
            and all(type(hits) is int and 0 <= hits <= 371 for hits in expected_cache))
    pair = []
    for pos in (1, 2):
        exit_row = read(f"preserved/client-{pos}-exited")
        r = exit_row["report"]
        require(exit_row["code"] == 0 and exit_row["rid"] == r["rid"])
        require(all(r[flag] for flag in ("ok", "error_free", "digest_match",
                                          "assignment_match", "stream_id_consistent")))
        require(r["prompt_tokens"] == 371 and type(r["cached_tokens"]) is int
                and r["cached_tokens"] == expected_cache[pos - 1]
                and r["completion_tokens"] == 192 and r["reasoning_tokens"] == 0
                and "reasoning_first_ns" not in r)
        stamps = r["chunk_ns"]
        require(len(stamps) == r["chunks"] and len(stamps) >= 2)
        require(stamps[0] == r["content_first_ns"] and stamps[-1] == r["content_last_ns"])
        require(r["start_ns"] <= r["body_ns"] <= stamps[0] <= stamps[-1] <= r["done_ns"] <= r["finish_ns"])
        pair.append(r)
    first, second = sorted(pair, key=lambda x: x["body_ns"])
    require(first["body_ns"] < second["body_ns"] and first["rid"] != second["rid"])
    rows = []
    for r in (first, second):
        t = r["chunk_ns"]
        g = [b - a for a, b in zip(t, t[1:])]
        rows.append(dict(events=len(t), second_largest_ns=sorted(g)[-2] if len(g)>1 else None,
                         **silence(g, 100_000_000)))
    return rows


if __name__ == "__main__":
    for directory in sys.argv[1:]:
        root = Path(directory)
        print(root.name, json.dumps(extract(root)))
