#!/usr/bin/env python3
"""Describe a verify_panels JSON report in chronological order, offline.

Pipe verify_panel_receipts.py with repeated --verify-dir arguments into this
script. Supply --planned-pairs only for a sample size fixed before collection.
One independent unit contains SNNS and NSSN (or the reverse), eight full
launches. A preselected [start_ns, stop_ns) must apply to every launch.

Fieller's interval inverts a two-sided paired t test for mean(N - R*S).
Coverage assumes independent identically distributed mirror pairs with
approximately normal contrasts. The verifier cannot establish this design,
physical conditions, or holdout status. No output certifies parity. Trial
digests identify reported binaries and capture code. Check them against
trusted copies before any external decision.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

if __package__:
    from . import verify_panel_receipts as panel
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import verify_panel_receipts as panel


require = panel.require
SECOND = 1_000_000_000
MIN_REVIEW_PAIRS = 8  # Screening guard, not a power or coverage guarantee.
EXTERNAL_CHECKS = (
    "Predeclared order, sample size, job schedule, analysis window and interval method",
    "Independent holdout pairs, approximately normal contrasts, no selection or optional stopping",
    "Chronology, complete unbroken runs, fresh workers, identical warmup and cooldown policy",
    "Same physical GPU UUID and PCI address, driver, power policy and background load, no CPU builds",
    "Pinned miner versions, binary hashes and arguments, same harness and no dropped receipts",
)


def _t975(df):
    # With t = sqrt(df)*tan(theta), the density is proportional to
    # cos(theta)**(df-1). Integrate by parts and bisect the central mass.
    def integral(theta):
        sine, cosine = math.sin(theta), math.cos(theta)
        power = df - 1
        value = sine if power % 2 else theta
        for p in range(2 + power % 2, power + 1, 2):
            value = (sine * cosine**(p - 1) + (p - 1) * value) / p
        return value

    low, high = 0.0, math.pi / 2
    target = .95 * integral(high)
    for _ in range(56):
        mid = (low + high) / 2
        if integral(mid) < target:
            low = mid
        else:
            high = mid
    return math.sqrt(df) * math.tan(high)


def _fieller(pairs):
    """Return a conservative [0, +infinity) if finite limits are unreliable."""
    k = len(pairs)
    if k < 2:
        return [0.0, None], "insufficient_pairs"
    x, y = zip(*pairs)  # S, N
    sx, sy = sum(x), sum(y)
    xx = k * sum(s*s for s in x) - sx*sx
    yy = k * sum(n*n for n in y) - sy*sy
    xy = k * sum(s*n for s, n in pairs) - sx*sy
    if not sx or yy*sx*sx - 2*xy*sx*sy + xx*sy*sy <= 0:
        return [0.0, None], "zero_denominator_or_degenerate_contrasts"
    q = _t975(k - 1)**2 / (k - 1)
    # Accept a*R**2 - 2*b*R + c <= 0.
    a, b, c = sx*sx - q*xx, sx*sy - q*xy, sy*sy - q*yy
    disc = b*b - a*c
    if a <= 0 or disc <= 0:
        return [0.0, None], "unbounded_or_unstable"
    root = math.sqrt(disc)
    return [max(0.0, (b - root) / a), (b + root) / a], None


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _verified(data):
    return (isinstance(data, dict) and data.get("passed") is True
            and type(data.get("cert_version")) is int and data["cert_version"] == 3
            and data.get("nbits") == panel.NBITS)


def _windows(data, start_ns, stop_ns):
    require(_verified(data) and type(data.get("duplicates_between_captures")) is int
            and data["duplicates_between_captures"] == 0, "failed or unverified union")
    runs, exact = data.get("captures"), data.get("exact_timing")
    require(type(exact) is bool and type(runs) is list and runs
            and (len(runs) == 4 or len(runs) % 8 == 0), "incomplete mirror pair")
    require(_verified(runs[0]), "invalid first capture")
    seconds = runs[0].get("seconds")
    require(type(seconds) in (float, int) and 20 <= seconds <= 117, "invalid trial duration")
    duration = int(seconds * SECOND)
    stop_ns = duration if stop_ns is None else stop_ns
    require(type(start_ns) is type(stop_ns) is int and 0 <= start_ns < stop_ns <= duration,
            "invalid analysis window")
    require(exact or (start_ns == 0 and stop_ns == duration), "rounded receipts cannot be sliced")

    seen, shapes, counts = set(), {}, []
    for run in runs:
        require(_verified(run) and run.get("reference_sha256") == panel.CHECKER_SHA256
                and run.get("upstream_commit") == panel.REFERENCE and run.get("seconds") == seconds
                and _digest(run.get("job_sha256")), "incompatible capture")
        mode, shape = run.get("mode"), run.get("shape")
        require(mode in ("s", "n") and type(shape) in (tuple, list), "unknown miner or shape")
        shape = tuple(shape)
        allowed = (panel.SHAPES["s"],) if mode == "s" else (panel.SHAPES["n"], panel.SHAPES["compact"])
        require(all(type(d) is int for d in shape) and shape in allowed
                and shapes.setdefault(mode, shape) == shape, "inconsistent geometry")
        keys = run.get("solution_keys")
        require(type(keys) is list and 1 <= len(keys) <= 384
                and all(type(run.get(k)) is int and run[k] == len(keys) for k in (
                    "receipts", "verified", "unique_solutions", "unique_raw_proofs",
                    "unique_verified_solutions")), "inconsistent solution counts")
        roots = run.get("unique_a_roots")
        require(type(roots) is int and 1 <= roots <= len(keys)
                and (mode == "s" or roots == len(keys)), "inconsistent A roots")
        for key in keys:
            require(_digest(key) and key not in seen, "missing or repeated solution")
            seen.add(key)
        stamps = run.get("receipt_ns")
        if exact:
            require(run.get("timing") == "recv_ns_[0,T)" and type(stamps) is list
                    and len(stamps) == len(keys) and all(type(t) is int and 0 <= t < duration for t in stamps)
                    and stamps == sorted(stamps), "incomplete or invalid receipt times")
            counts.append(sum(start_ns <= t < stop_ns for t in stamps))
        else:
            require(run.get("timing") == "legacy_rounded_s" and stamps is None, "mixed receipt formats")
            counts.append(len(keys))
    require(type(data.get("unique_verified_solutions")) is int
            and data["unique_verified_solutions"] == len(seen), "inconsistent union")
    return counts, duration, stop_ns


def _conditions(runs, duration):
    if all(run.get("trial") is None for run in runs):
        return None
    host, modes, seen = None, {}, set()
    end_ns = 0
    for run in runs:
        trial = run.get("trial")
        require(trial is not None and run.get("receipt_ns") is not None,
                "cannot mix trials and untracked captures")
        mode = run["mode"]
        card, worker = panel.trial_identity(trial, mode, tuple(run["shape"]) == panel.SHAPES["compact"],
                                            run["seconds"], run["receipts"])
        require(host is None or card == host, "different device, driver or capture program")
        host = card
        require(modes.setdefault(mode, worker) == worker, "mixed worker binaries, modes or instrumentation")
        require(trial["start_ns"] >= end_ns and trial["trial_sha256"] not in seen,
                "duplicate, out-of-order or overlapping trial")
        end_ns = trial["start_ns"] + duration
        seen.add(trial["trial_sha256"])
    n_mode, batch, progress, timed, pipe, _, n_exe = modes["n"]
    return dict(gpu_sha256=host[0], device_index=host[1], pci_bus_id=host[2], driver_version=host[3],
                capture_sha256=host[4], run_mode=n_mode, batch=batch, progress=progress,
                attempt_timing=timed, pipe=pipe, neuro_executable_sha256=n_exe,
                srb_executable_sha256=modes["s"][-1])


def analyze(data, *, start_ns=0, stop_ns=None, planned_pairs=None):
    counts, duration, stop_ns = _windows(data, start_ns, stop_ns)
    runs, blocks = data["captures"], []
    for i in range(0, len(runs), 4):
        quartet = runs[i:i + 4]
        order = "".join(run["mode"] for run in quartet).upper()
        require(order in ("SNNS", "NSSN") and (not blocks or order != blocks[-1]["order"]),
                "expected alternating SNNS/NSSN blocks in collection order")
        job = quartet[0]["job_sha256"]
        require(all(run["job_sha256"] == job for run in quartet), "unmatched jobs in block")
        values = counts[i:i + 4]
        n = sum(value for miner, value in zip(order, values) if miner == "N")
        blocks.append(dict(order=order, job_sha256=job, counts=values, n=n, s=sum(values) - n))

    conditions = _conditions(runs, duration)
    pairs = [(a["s"] + b["s"], a["n"] + b["n"]) for a, b in zip(blocks[::2], blocks[1::2])]
    require(planned_pairs is None or (type(planned_pairs) is int and planned_pairs > 0
            and planned_pairs == len(pairs)), "actual sample differs from fixed plan")
    n, s = sum(b["n"] for b in blocks), sum(b["s"] for b in blocks)
    seconds = (stop_ns - start_ns) * 2 * len(blocks) / SECOND
    ci, reason = _fieller(pairs)
    blockers = [reason] if reason else []
    if conditions is None:
        blockers.append("missing_trial_evidence")
    elif not conditions["progress"]:
        blockers.append("missing_neuro_progress")
    elif conditions["attempt_timing"]:
        blockers.append("diagnostic_attempt_timing")
    if not data["exact_timing"]:
        blockers.append("rounded_legacy_receipts")
    if len(pairs) < MIN_REVIEW_PAIRS:
        blockers.append("too_few_mirror_pairs")
    if planned_pairs is None:
        blockers.append("sample_size_not_supplied")
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                            allow_nan=False).encode()).hexdigest()
    return dict(schema="neuro.paired-panel.v1", report_sha256=fingerprint, nbits=panel.NBITS,
                min_review_pairs=MIN_REVIEW_PAIRS, cert_version=3,
                window_ns=[start_ns, stop_ns], full_duration_ns=duration, exact_timing=data["exact_timing"],
                conditions=conditions, blocks=blocks, mirror_pairs=len(pairs), planned_pairs=planned_pairs,
                seconds_per_miner=seconds, n=n, s=s, n_per_s=n/seconds, s_per_s=s/seconds,
                R=n/s if s else None, sample_ge_one=n >= s if s else None,
                ci95=ci, interval_method="paired Fieller t, null upper bound means unbounded",
                lower_ge_one=ci[0] >= 1 if not blockers else None,
                lower_gt_one=ci[0] > 1 if not blockers else None,
                review_blockers=blockers, external_checks=EXTERNAL_CHECKS,
                status="descriptive_only" if blockers else "requires_external_review",
                parity_confirmed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planned-pairs", type=int)
    parser.add_argument("--start-ns", type=int, default=0)
    parser.add_argument("--stop-ns", type=int)
    args = parser.parse_args()
    try:
        result = analyze(json.load(sys.stdin, object_pairs_hook=panel.metadata_object), **vars(args))
    except (ValueError, RecursionError) as error:
        parser.error(str(error))
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
