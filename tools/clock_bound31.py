"""Audit the two existing preflight observations before enforcing their limits.

Callbacks supply decoded data and durable storage. This module has no transport,
source configuration or clock control. A monotonic timer measures failed calls.
"""

from time import monotonic_ns

NS = 10**9
BOUND_FIELDS = (
    "rtt_ns",
    "lo_ns",
    "hi_ns",
    "center_low_ns",
    "center_high_ns",
    "sample_ns",
    "reserve_ns",
)


def _empty_bound():
    # Missing is distinct from a measured zero, including on receive failure.
    return dict.fromkeys(BOUND_FIELDS) | {
        "valid": False,
        "accepted": False,
        "uncertainty_ns": None,
        "includes_zero": None,
        "age_ns": None,
        "posted_ns": None,
        "server_span_ns": None,
        "slack_ns": None,
        "overlap_ns": None,
        "overlap_ok": None,
        "checks": {},
    }


def limits(r, audit):
    """Populate only derived durations and predicates. Never serialize input r."""
    checks = audit["checks"]
    z, m, q = r["send"]
    for key in ("posted", "read"):
        wall, mono, boot = r[key]
        a, t, u = wall - z, mono - m, boot - q
        audit[key + "_wall_gap_ns"] = a - t
        audit[key + "_boot_gap_ns"] = u - t
        checks[key + "_age"] = 0 < min(a, t, u) and max(a, t, u) < 1_300_000_000
        checks[key + "_boot"] = abs(u - t) < 1_000_000
        checks[key + "_wall"] = abs(a - t) < 3_000_000
    b = r["posted"][0] - z
    x, y = (r[k] * NS // 2**32 - 2208988800 * NS - z for k in ("n2", "n3"))
    v = r["t4"] - z
    age = r["read"][0] - z
    checks.update(
        receive_order=0 < b < v <= age,
        remote_span=0 <= y - x <= v,
        stratum=1 <= r["stratum"] <= 14,
        leap=not r["li"],
        version=r["ver"] == 4,
        nonce=bool(r["nonce_ok"]),
        delay=r["delay"] >= 0,
        dispersion=r["disp"] >= 0,
        rtt=v <= 460_000_000,
    )
    audit.update(
        rtt_ns=v,
        sample_ns=age,
        age_ns=r["read"][1] - m,
        posted_ns=b,
        server_span_ns=y - x,
        slack_ns=v - (y - x) - b,
        stratum=r["stratum"],
        root_delay_q16=r["delay"],
        root_dispersion_q16=r["disp"],
    )
    # Preserve diagnostic numbers for stale/slow samples. Never infer an
    # interval from an untrusted reply, invalid ordering or a discontinuity.
    valid = all(checks.values())
    if not all(
        ok for key, ok in checks.items() if key not in ("posted_age", "read_age", "rtt")
    ):
        return
    e = 3_000_000 + ((r["delay"] + 2 * r["disp"]) * NS + 131071) // 131072
    lo, hi = y - v - e, x + 1 + e
    c, d = (x + y - b - v) // 2 - e, (x + y + 3 - v) // 2 + e
    checks.update(
        lower_ok=-NS <= lo,
        upper_ok=hi <= NS,
        lo_le_c=lo <= c,
        c_le_d=c <= d,
        d_le_hi=d <= hi,
        sign_known=lo > 0 or hi < 0,
    )
    audit.update(
        valid=valid,
        accepted=all(checks.values()),
        lo_ns=lo,
        hi_ns=hi,
        center_low_ns=c,
        center_high_ns=d,
        reserve_ns=e,
        uncertainty_ns=(hi - lo + 1) // 2,
        includes_zero=lo <= 0 <= hi,
    )


def probe_pair(acquire, persist, pause):
    """Persist each attempted sample, then enforce unchanged single and pair gates.

    acquire(r, checks) fills private input and boolean wire checks or raises.
    persist(index, audit) must raise on any failed write. No retry on failure.
    """
    rows = []
    for index in (1, 2):
        if index == 2:
            pause(2.15)
        audit, r = _empty_bound(), {}
        started = monotonic_ns()
        stage = "acquire"
        try:
            acquire(r, audit["checks"])
            stage = "limits"
            limits(r, audit)
            if rows and audit["valid"]:
                prev = rows[0]
                overlap = min(prev["hi_ns"], audit["hi_ns"]) - max(
                    prev["lo_ns"], audit["lo_ns"]
                )
                audit.update(overlap_ns=overlap, overlap_ok=overlap > 0)
        except Exception as exc:
            if stage == "acquire":
                if "read" in r:
                    stage = "decode"
                elif audit["checks"].get("sent"):
                    stage = "receive"
                elif "send" in r:
                    stage = "send"
            # Never include exception text, addresses or packet data.
            audit["error"] = type(exc).__name__
            audit["elapsed_ns"] = monotonic_ns() - started
            if isinstance(exc, OSError):
                audit["errno"] = exc.errno
            raise
        finally:
            audit["index"] = index
            failures = [k for k, ok in audit["checks"].items() if not ok]
            if "error" in audit and stage == "send" and "received" in failures:
                failures.remove("received")  # Receive was never attempted.
            if audit["overlap_ok"] is False:
                failures.append("overlap_ok")
            audit["failed_checks"] = failures
            audit["stage"] = (
                stage
                if "error" in audit or not audit["accepted"]
                else ("overlap" if audit["overlap_ok"] is False else "complete")
            )
            if "send" in r and "posted" in r:
                audit["posted_ns"] = r["posted"][0] - r["send"][0]
            if "send" in r and "read" in r:
                audit["age_ns"] = r["read"][1] - r["send"][1]
                audit["sample_ns"] = r["read"][0] - r["send"][0]
            persist(index, audit)
        if not audit["accepted"] or (index == 2 and not audit["overlap_ok"]):
            raise AssertionError("clock bound")
        rows.append({k: audit[k] for k in BOUND_FIELDS})
    return rows, r["send"][1]
