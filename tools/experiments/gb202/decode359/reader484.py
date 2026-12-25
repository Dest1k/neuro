# SPDX-License-Identifier: MIT
"""Passive STARTUP263 capture on DP engine 0. No GPU or admission interface.

Bind before the first record in the writer's network and clock namespaces.
Intervals cover observed frontend callbacks only, with times relative to bind.
They cannot establish overlap on any GPU. All output states are HOLD.

reader484 adds a bounded, count-only summary of the available phase fields in
details:no_timestamp packets. It does not change their original phase key,
timing arithmetic, TTL accounting, failure handling, or HOLD state. The
summary has no timestamps; receive time is never used as computation time.
"""
import argparse
from collections import Counter, deque
import importlib.util
import json
import math
import os
from pathlib import Path
import time


_DETAIL_SIGNS = ("prefill", "mixed", "decode", "dummy", "unknown")
_DETAIL_COUNTER_FIELDS = (
    "is_dummy", "ctx_requests", "ctx_tokens",
    "generation_requests", "generation_tokens",
)


def _reader_type(bridge_dir):
    directory = bridge_dir or os.environ.get("NEURO_BRIDGE244_DIR")
    if not directory:
        from bridge244 import SnapshotReader
        return SnapshotReader
    path = Path(directory) / "bridge244.py"
    spec = importlib.util.spec_from_file_location("bridge244", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SnapshotReader


def _phase(packet):
    if packet.kind != "snapshot":
        return packet.kind
    stats = packet.stats
    if stats["is_dummy"]:
        return "dummy"
    ctx = stats["ctx_requests"] or stats["ctx_tokens"]
    gen = stats["generation_requests"] or stats["generation_tokens"]
    if ctx:
        return "mixed" if gen else "prefill"
    return "decode" if stats["generation_requests"] and stats["generation_tokens"] else "unknown"


def _detail_phase(stats):
    """Classify only the fields available in details:no_timestamp.

    This mirrors the snapshot decision in _phase without changing it. It uses
    no receive time and no timestamp field (none exist in this kind).
    """
    if stats["is_dummy"]:
        return "dummy"
    ctx = stats["ctx_requests"] or stats["ctx_tokens"]
    gen = stats["generation_requests"] or stats["generation_tokens"]
    if ctx:
        return "mixed" if gen else "prefill"
    return "decode" if stats["generation_requests"] and stats["generation_tokens"] else "unknown"


def _boottime_ns():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def _observe(reader, origin, deadline):
    # Keep a rolling history of runs, with full-session counters even on overflow.
    runs = deque(maxlen=256)
    phases = Counter()
    batches = packets = run_count = expiries = iteration_gaps = 0
    max_batch = max_gap = max_delivery = 0
    max_frontend = last = expiry = last_iteration = None
    # Fixed-size additions: only counts, no per-packet history and no times.
    no_timestamp_signs = dict.fromkeys(_DETAIL_SIGNS, 0)
    no_timestamp_counters = dict.fromkeys(
        ("packets",) + _DETAIL_COUNTER_FIELDS, 0
    )
    outcome = "deadline"
    while True:
        remaining_ns = deadline - _boottime_ns()
        if remaining_ns <= 0:
            break
        try:
            # Never ask SnapshotReader to revalidate its cached packet on silence.
            # A new datagram still faces the original TTL and sequence checks.
            if not reader.wait_readable(min(1.0, remaining_ns / 1e9)):
                continue
            if _boottime_ns() >= deadline:
                break
            result = reader.read()
        except OSError:
            outcome = "transport"
            break
        if result.error or not result.observations:
            outcome = result.error or "no_data"
            break
        received = time.monotonic_ns()
        wall = time.time_ns()
        batches += 1
        max_batch = max(max_batch, len(result.observations))
        for packet in result.observations:
            source = packet.source_time_ns
            delivery = received - source
            relative = source - origin
            lag = packet.stats.get("frontend_lag_ns")
            age = max(delivery + (lag or 0), wall - packet.stats.get("iteration_wall_ns", wall))
            if relative < 0 or delivery < 0 or (last is not None and relative < last):
                outcome = "integrity"
                break
            if age >= reader.ttl_ns:
                outcome = "stale"
                break
            phase = _phase(packet)
            index = packet.stats.get("iteration_index")
            gap = index is not None and last_iteration is not None and index != last_iteration + 1
            if index is not None:
                last_iteration = index
            iteration_gaps += int(gap)
            expired = expiry is not None and received >= expiry
            expiries += int(expired)
            expiry = received + reader.ttl_ns - age
            if last is not None:
                max_gap = max(max_gap, relative - last)
            if expired or gap or not runs or runs[-1]["phase"] != phase:
                run_count += 1
                runs.append(dict(phase=phase, first_ns=relative, count=0))
            runs[-1]["last_ns"] = last = relative
            runs[-1]["count"] += 1
            phases[phase] += 1
            packets += 1
            if packet.kind == "details:no_timestamp":
                no_timestamp_signs[_detail_phase(packet.stats)] += 1
                no_timestamp_counters["packets"] += 1
                for name in _DETAIL_COUNTER_FIELDS:
                    no_timestamp_counters[name] += packet.stats[name]
            max_delivery = max(max_delivery, delivery)
            if lag is not None:
                max_frontend = max(max_frontend or 0, lag)
        if outcome != "deadline":
            break
    end = time.monotonic_ns()
    tail_expired = expiry is not None and end >= expiry
    return dict(schema="reader484.v1", state="HOLD", outcome=outcome,
                elapsed_ns=end - origin, packets=packets, phases=dict(phases),
                batches=batches, max_batch=max_batch, max_gap_ns=max_gap if packets > 1 else None,
                max_delivery_ns=max_delivery if packets else None, max_frontend_ns=max_frontend,
                iteration_gaps=iteration_gaps, expiries=expiries + int(tail_expired),
                tail_expired=tail_expired, omitted_runs=run_count - len(runs),
                callback_runs=list(runs),
                no_timestamp_summary=dict(
                    signs=no_timestamp_signs,
                    counters=no_timestamp_counters,
                ))


def collect(*, max_seconds, bridge_dir=None, channel=None, generation=None, ready=None):
    """Observe for an operator-specified finite duration, without reconnecting."""
    if (type(max_seconds) not in (int, float) or not math.isfinite(max_seconds)
            or not 1e-9 <= max_seconds <= (2**63 - 1) / 1e9):
        raise ValueError("invalid duration")
    deadline = _boottime_ns() + int(max_seconds * 1e9)
    if channel is None:
        channel = os.environ.get("NEURO_BRIDGE244_CHANNEL")
    if generation is None:
        generation = int(os.environ.get("NEURO_BRIDGE244_GENERATION", "0"), 0)
    reader_type = _reader_type(bridge_dir)
    origin = time.monotonic_ns()
    with reader_type(channel, generation, engine_index=0) as reader:
        if _boottime_ns() >= deadline:
            raise TimeoutError("deadline before bind")
        if ready is not None:
            ready()
        return _observe(reader, origin, deadline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-seconds", required=True, type=float)
    parser.add_argument("--bridge-dir", type=Path)
    args = parser.parse_args()

    def bound():
        print(json.dumps(dict(schema="reader484.v1", state="HOLD", event="bound")), flush=True)

    try:
        report = collect(max_seconds=args.max_seconds, bridge_dir=args.bridge_dir, ready=bound)
    except (OSError, ImportError, ValueError, TypeError, OverflowError):
        report = dict(schema="reader484.v1", state="HOLD", outcome="setup_error")
    print(json.dumps(report, separators=(",", ":")), flush=True)
    return 0 if report["outcome"] == "deadline" and report["packets"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
