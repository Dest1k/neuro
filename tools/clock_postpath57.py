"""Offline duration accounting for POSTPATH57. No network, clock control or admission."""

import csv
import json

from tools.clock_edge33 import MARKS, required_savings, split_ticks
from tools.clock_public50 import NS, RTT, require
from tools.clock_publiclive54 import DATA, analyze, read_pair

DOCS = DATA.parent
RESERVE = DOCS / "gb202-clockres56-20261220.json"


def edge(row):
    """Use local edge durations only. open is just before Send, sent is after it."""
    t = {name: int(row[name + "_ticks"]) for name in MARKS}
    split_ticks(t)
    return {
        "dns_ns": 100 * (t["dns"] - t["profile"]),
        "frame_to_send_call_ns": 100 * (t["open"] - t["frame"]),
        "send_call_ns": 100 * (t["sent"] - t["open"]),
        "sent_to_reply_ns": 100 * (t["reply"] - t["sent"]),
        "validate_ns": 100 * (t["validated"] - t["reply"]),
    }


def breakdown(row):
    # The edge interval is nested in the bridge interval. Write may return
    # after the bridge read. End the inner interval BEFORE Write instead.
    e = edge(row)
    bridge = row["bridge_reply_first_ns"] - row["bridge_frame_begin_ns"]
    inside = 100 * (row["validated_ticks"] - row["frame_ticks"])
    require(0 < inside <= bridge <= row["rtt_ns"], "interval nesting")
    return {
        "prep_ns": row["prep_ns"],
        "rtt_ns": row["rtt_ns"],
        "bridge_ns": bridge,
        **e,
        "other_inside_bridge_ns": bridge - inside,
        "outside_bridge_ns": row["rtt_ns"] - bridge,
        "read_after_kernel_ns": row["sample_ns"] - row["rtt_ns"],
    }


def compare(probes):
    """Account for both probes, including a rejected second exchange."""
    require(len(probes) == 2, "incomplete pair")
    rows = []
    for p in probes:
        v, span, e = (p[k] for k in ("rtt_ns", "server_span_ns", "reserve_ns"))
        require(0 <= span <= v and 0 < p["posted_ns"] < v <= p["sample_ns"], "order")
        x = p["hi_ns"] - e - 1
        z = p["lo_ns"] + e
        require(x + span - z == v, "timestamp identity")
        checks = p["checks"]
        require(checks["rtt"] is (v <= RTT), "RTT verdict")
        require(checks["upper_ok"] is (p["hi_ns"] <= NS), "upper verdict")
        require(p["accepted"] is all(checks.values()), "verdict")
        require(
            all(
                checks[k]
                for k in ("sent", "echo", "source", "kernel_stamp", "ntp_order")
            ),
            "stamps",
        )
        rows.append(
            {
                "t2_minus_t1_ns": x,
                "t3_minus_t4_ns": z,
                "read_after_kernel_ns": p["sample_ns"] - v,
                "failed": sorted(k for k, ok in checks.items() if not ok),
                **required_savings(v, p["hi_ns"]),
            }
        )
    a, b = rows
    direct = b["t2_minus_t1_ns"] - a["t2_minus_t1_ns"]
    return {
        "both": rows,
        "delta_t2_t1_ns": direct,
        "delta_t3_t4_ns": b["t3_minus_t4_ns"] - a["t3_minus_t4_ns"],
        "delta_rtt_ns": probes[1]["rtt_ns"] - probes[0]["rtt_ns"],
        "upper_if_only_rtt_excess_saved_before_t2_ns": probes[1]["hi_ns"]
        - b["total_ns"],
        "rtt_if_upper_excess_saved_before_t2_ns": probes[1]["rtt_ns"]
        - b["before_source_ns"],
    }


def report():
    earlier = {}
    for case in ("clockedge33", "clockwarm34", "clockfirst35"):
        with (DOCS / f"gb202-{case}-20261219.csv").open(
            encoding="utf-8", newline=""
        ) as stream:
            rows = list(csv.DictReader(stream, strict=True))
        require([r["sample"] for r in rows] == ["1", "2"], "historical pair")
        earlier[case] = [dict(edge(r), failed=r["failed"]) for r in rows]
    diagnostic = read_pair()
    analyze(diagnostic)
    return {
        "historical_controls": earlier,
        "publiclive54": [breakdown(r) for r in diagnostic],
        "clockres56": compare(
            json.loads(RESERVE.read_text(encoding="utf-8"))["probes"]
        ),
    }


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
