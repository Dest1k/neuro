# SPDX-License-Identifier: MIT
"""Local transport-only overhead; no vLLM, inference, GPU or network listener."""
import argparse
import json
from pathlib import Path
import secrets
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotAdapter, SnapshotReader


def stats(index):
    details = SimpleNamespace(iteration_index=index, num_ctx_requests=0,
        num_ctx_tokens=0, num_generation_requests=1, num_generation_tokens=6,
        elapsed_ms=1.25, is_dummy=False)
    return SimpleNamespace(num_running_reqs=1, num_waiting_reqs=0,
        num_skipped_waiting_reqs=0, kv_cache_usage=.5, iteration_details=details,
        iteration_timestamp=time.time())


def summary(values):
    ordered = sorted(values)
    return {
        "p50_ns": ordered[(len(ordered) * 50 - 1) // 100],
        "p95_ns": ordered[(len(ordered) * 95 - 1) // 100],
        "p99_ns": ordered[(len(ordered) * 99 - 1) // 100],
        "max_ns": ordered[-1],
        "mean_ns": sum(values) // len(values),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=5000)
    args = parser.parse_args()
    if not 100 <= args.iterations <= 100_000:
        parser.error("iterations must be 100..100000")
    channel = f"bench-{secrets.token_hex(8)}"
    reader = SnapshotReader(channel, 1)
    writer = SnapshotAdapter(channel, 1)
    writes, reads = [], []
    for index in range(args.iterations):
        begin = time.perf_counter_ns()
        assert writer.record(stats(index), stats(index))
        written = time.perf_counter_ns()
        result = reader.read()
        end = time.perf_counter_ns()
        assert result.valid, result.error
        assert result.snapshot.sequence == index + 1
        writes.append(written - begin)
        reads.append(end - written)
    writer.close()
    reader.close()
    print(json.dumps(dict(schema="bridge244.transport-only.v1",
        iterations=args.iterations, record=summary(writes), read=summary(reads))))


if __name__ == "__main__":
    main()
