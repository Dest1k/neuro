# SPDX-License-Identifier: MIT
"""Threshold-time lag between the paired OBS and Q grouped counters."""
import progress
import serial417


def _stream(report, anchor):
    samples = report["usage_samples"][1:]
    if anchor == "start":
        origin = report["start_ns"]
    else:
        origin = samples[0][0]
    return [(stamp - origin, count) for stamp, count in samples]


def _analysis(q_stream, obs_stream, tolerance_ns):
    return {
        "compare": progress.compare(q_stream, obs_stream),
        "run_lag": progress.run_lag(q_stream, obs_stream, tolerance_ns),
    }


def compare(records, *, seal, activations, plans, verified, same_recipe,
            tolerance_ns):
    """Compare grouped counter thresholds, with Q as the base stream."""
    captured = serial417.captures(
        records,
        seal=seal,
        activations=activations,
        plans=plans,
        verified=verified,
        same_recipe=same_recipe,
    )
    if captured.get("observer_minus_q") is None:
        return None
    measured = captured["measurements"]
    if (measured["OBS"].get("groups") is None
            or measured["Q"].get("groups") is None):
        return None

    q = records["Q"]["event"]["report"]
    obs = records["OBS"]["event"]["report"]
    return {
        "relative_to_start": _analysis(
            _stream(q, "start"),
            _stream(obs, "start"),
            tolerance_ns,
        ),
        "relative_to_first_group": _analysis(
            _stream(q, "first_group"),
            _stream(obs, "first_group"),
            tolerance_ns,
        ),
    }
