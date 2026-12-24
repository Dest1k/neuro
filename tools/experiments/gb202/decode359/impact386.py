# SPDX-License-Identifier: MIT
"""Offline C vs passive observer, using verified synthetic LIVE19 exits only.

The operator supplies the independently verified operation, mode, planned
client order and recipe. Reports cannot establish these or prove a callback.
No raw identifiers, absolute timestamps or response content in the output.
"""
from dataclasses import dataclass

from quality359 import Leg, Stream, freeze, require
from replay380 import summarize

PROFILE = "7bb88136820be2449e105273a7f87458b5f48ddb60369520e6908239dfc3d137"
CONTENT = "8fde6d00e54b345c2a5e26caa2df48ab750cb2b336c476ff21269f266c154f5d"


@dataclass(frozen=True)
class Capture:
    leg: Leg
    order: tuple
    spacing: dict


def capture(exits, *, order, mode, run, signature, verified):
    """Use original exit rows in scheduled slot order, never sorted by arrival."""
    require(verified is True and mode in ("C", "observer"))
    require(len(exits) == len(order) == 2)
    reports = []
    for event in exits:
        r = event["report"]
        require(type(event["code"]) is int and event["code"] == 0 and event["rid"] == r["rid"])
        require(r["http_status"] == 200 and r["error"] is None
                and r["profile_sha256"] == PROFILE and r["content_sha256"] == CONTENT)
        require(type(r["finish_ns"]) is int and r["finish_ns"] > r["eof_ns"])
        reports.append(r)
    # Includes digest, status, profile, cache, chunk/usage alignment and EOF.
    spacing = summarize(reports, list(order))
    streams = tuple(Stream(r["start_ns"], r["finish_ns"],
                           tuple((t, n) for t, n in r["usage_samples"][1:]),
                           r["prompt_tokens"], r["cached_tokens"], r["completion_tokens"])
                    for r in reports)
    return Capture(Leg(signature, run, mode, streams, verified, None), tuple(order), spacing)


def change(ref, value):
    # All comparisons are exact in quality359. Round only for display.
    return dict(clean=float(ref), observer=float(value), delta=float(value - ref),
                percent=round(float(100 * (value - ref) / ref), 4) if ref else None)


def baseline(clean):
    """Freeze the existing pilot bounds on C before measuring the candidate."""
    screen = freeze(clean.leg)
    _, _, reference, rate = screen.controls[0]

    def compare(observed):
        require(not set(clean.order).intersection(observed.order))
        result = screen.compare(observed.leg)
        rows = []
        for a, b in zip(reference, result["streams"], strict=True):
            rows.append({key: change(getattr(a, key), getattr(b, key)) for key in
                         ("ttfc_ns", "full_ns", "p95_gap_ns", "worst_gap_ns",
                          "delivered_tps", "groups")})
        return dict(state="HOLD", scope="client_only", streams=rows,
                    cohort_tps=change(rate, result["cohort_tps"]),
                    spacing_ns=dict(clean=clean.spacing, observer=observed.spacing),
                    pilot_within_bounds=result["pilot_within_bounds"],
                    failures=result["failures"], tail_acceptance=None)
    return compare
