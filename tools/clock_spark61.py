"""Offline diagnostic bounds for one guest-to-Spark exchange. No admission logic."""

NS = 1_000_000_000
AGE_LIMIT = 1_300_000_000
RTT_LIMIT = 460_000_000
FIELDS = (
    "t2_ns",
    "t3_ns",
    "rtt_ns",
    "posted_ns",
    "read_ns",
    "delay_q16",
    "dispersion_q16",
    "spark_pre_ns",
    "spark_post_ns",
)


def diagnostic(sample):
    """Return one CLOCKBOUND31 interval with Spark uncertainty, rounded outward.

    T2 and T3 are signed floor-rounded differences from guest T1. T4 is the
    kernel receive timestamp. The two Spark bounds must cover this exchange,
    including ageing and independent checks, excluding the common 3 ms.
    wire_ok must attest packet binding, source, timestamp continuity and
    coverage. No single result establishes pair overlap, UTC or GPU readiness.
    """
    checks = {}
    out = dict.fromkeys(
        (
            "rtt_ns",
            "server_span_ns",
            "packet_root_ns",
            "reserve_ns",
            "lo_ns",
            "hi_ns",
            "center_low_ns",
            "center_high_ns",
            "uncertainty_ns",
            "bound_ns",
        )
    )

    def summary():
        return {
            **out,
            "checks": checks,
            "failed_checks": [k for k, ok in checks.items() if not ok],
        }

    # Never echo an unexpected key, a raw input object or an exception.
    if type(sample) is not dict:
        checks["schema"] = False
        return summary()
    checks["schema"] = sample.keys() == {*FIELDS, "wire_ok"}
    checks["wire_ok"] = sample.get("wire_ok") is True
    bad = [k for k in FIELDS if type(sample.get(k)) is not int]
    if bad or not checks["schema"]:
        checks.update(dict.fromkeys(bad, False))
        return summary()

    x, y = sample["t2_ns"], sample["t3_ns"]
    v, b, age = sample["rtt_ns"], sample["posted_ns"], sample["read_ns"]
    delay, dispersion = sample["delay_q16"], sample["dispersion_q16"]
    pre, post = sample["spark_pre_ns"], sample["spark_post_ns"]
    out.update(rtt_ns=v, server_span_ns=y - x)
    checks.update(
        receive_order=0 < b < v <= age,
        remote_span=0 <= y - x <= v,
        delay=0 <= delay < 2**31,
        dispersion=0 <= dispersion < 2**32,
        spark_pre=pre >= 0,
        spark_post=post >= 0,
    )
    trustworthy = all(checks.values())
    checks.update(
        posted_age=0 < b < AGE_LIMIT,
        read_age=0 < age < AGE_LIMIT,
        rtt=0 < v <= RTT_LIMIT,
    )
    if not trustworthy:
        return summary()

    # Packet and Spark estimates cover the same upstream path. Count it once.
    root = delay + 2 * dispersion
    packet = (root * NS + 131071) // 131072
    e = 3_000_000 + max(packet, pre, post)
    lo, hi = y - v - e, x + 1 + e
    c = (x + y - b - v) // 2 - e
    d = (x + y + 3 - v) // 2 + e
    checks.update(
        root_distance=root < 131072,
        lower_ok=-NS <= lo,
        upper_ok=hi <= NS,
        lo_le_c=lo <= c,
        c_le_d=c <= d,
        d_le_hi=d <= hi,
        sign_known=lo > 0 or hi < 0,
    )
    # Keep numeric evidence even when RTT, freshness or offset checks failed.
    out.update(
        packet_root_ns=packet,
        reserve_ns=e,
        lo_ns=lo,
        hi_ns=hi,
        center_low_ns=c,
        center_high_ns=d,
        uncertainty_ns=(hi - lo + 1) // 2,
        bound_ns=max(abs(lo), abs(hi)),
    )
    return summary()
