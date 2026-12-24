# SPDX-License-Identifier: MIT
"""Bounded shadow collection with finite select waits, never active polling."""
import math
import time

from bridge244 import SnapshotReader, TTL_NS
from shadow254 import shadow_report


def _expiry_seconds(latest, ttl_ns, monotonic_ns, wall_ns):
    expiry = latest.source_time_ns + ttl_ns - monotonic_ns
    iteration_wall_ns = latest.stats.get("iteration_wall_ns")
    if iteration_wall_ns is not None:
        expiry = min(expiry, iteration_wall_ns + ttl_ns - wall_ns)
    return max(0, expiry / 1_000_000_000)


def collect(channel, generation, *, engine_index=0, ttl_ns=TTL_NS,
            max_seconds=5.0, max_results=64, ready=None):
    if (type(max_seconds) is bool or not isinstance(max_seconds, (int, float))
            or not math.isfinite(max_seconds) or not 0 < max_seconds <= 3600):
        raise ValueError("invalid collection deadline")
    if type(max_results) is not int or not 1 <= max_results <= 1024:
        raise ValueError("invalid result bound")

    started = time.monotonic_ns()
    deadline = time.monotonic() + max_seconds
    results = []
    outcome = None
    reader = SnapshotReader(channel, generation, engine_index=engine_index, ttl_ns=ttl_ns)
    try:
        if ready is not None:
            ready()
        while outcome is None:
            if len(results) >= max_results:
                outcome = "bounded"
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if results and results[-1].error == "no_data":
                    outcome = "deadline"
                else:
                    result = reader.read()
                    results.append(result)
                    outcome = (result.error if result.error is not None and result.error != "no_data"
                               else "deadline")
                break
            timeout = remaining
            latest = reader.last_snapshot
            if latest is not None:
                expiry = _expiry_seconds(latest, ttl_ns, time.monotonic_ns(), time.time_ns())
                timeout = min(remaining, expiry)
            reader.wait_readable(timeout)
            result = reader.read()
            results.append(result)
            if result.error is not None and result.error != "no_data":
                outcome = result.error
    except OSError:
        outcome = "transport"
    finally:
        reader.close()

    return {
        "schema": "collect257.v1",
        "outcome": outcome,
        "complete": outcome == "stop",
        "elapsed_ns": time.monotonic_ns() - started,
        "result_count": len(results),
        "shadow": shadow_report(results),
    }
