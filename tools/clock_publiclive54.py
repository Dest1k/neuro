"""Recompute the two PUBLICLIVE54 observations offline from anonymized deltas.

The CSV cannot attest packet identity or service state. No live admission here.
"""

import csv
import json
from pathlib import Path

from tools.clock_edge33 import MARKS, split_ticks
from tools.clock_public50 import BRIDGE, EDGE, MS, NS, RTT, require

DATA = Path(__file__).resolve().parents[1] / "docs" / "gb202-publiclive54-20261220.csv"
BRIDGE_MARKS = [
    "start",
    "tcp_begin",
    "tcp_end",
    "connect_begin",
    "connect_written",
    "connect_ready",
    "frame_begin",
    "frame_end",
    "reply_first",
    "reply_end",
    "eof",
]


def read_pair(path=DATA):
    with path.open(encoding="utf-8", newline="") as stream:
        header, *rows = csv.reader(stream, strict=True)
    require(len(header) == len(set(header)), "duplicate column")
    return [
        {k: int(v) if v else None for k, v in zip(header, row, strict=True)}
        for row in rows
    ]


def stages(r):
    # Three local timelines. Never subtract stamps from different machines.
    edge = {k: r[k + "_ticks"] for k in MARKS}
    split_ticks(edge)
    require(
        edge["read"] <= r["first_begin_ticks"] <= r["first_end_ticks"] <= edge["frame"]
        and 100 * edge["closed"] < EDGE,
        "edge",
    )
    b = {k: r["bridge_" + k + "_ns"] for k in BRIDGE_MARKS}
    q = r["queued_ns"]
    require(
        list(b.values()) == sorted(b.values())
        and q >= 0
        and b["start"] >= 0
        and b["eof"] + q <= r["before_send_ns"] < BRIDGE,
        "bridge",
    )
    require(
        b["connect_ready"] + q
        <= r["bridge_ready_ns"]
        <= r["rx_ns"]
        <= r["rx_ns"] + r["rx_queue_ns"]
        <= r["spent_ns"]
        <= b["frame_begin"] + q
        and r["spent_ns"] < EDGE - RTT,
        "bridge preparation",
    )
    # prep_ns is the maximum of three elapsed clocks. The same wall clock
    # supplies both the full duration to kernel reception and the NTP RTT.
    prep_wall = r["full_to_kernel_ns"] - r["rtt_ns"]
    require(
        0 < r["ready_kernel_ns"] <= prep_wall <= r["prep_ns"] < EDGE - RTT
        and r["ready_kernel_ns"] <= r["ready_ns"] <= r["prep_ns"]
        and r["prep_ns"] - prep_wall < 4 * MS
        and r["whole_ns"] >= r["age_ns"] + r["prep_ns"] - 3 * MS,
        "guest preparation",
    )
    return b["connect_ready"] - b["tcp_begin"], prep_wall


def bounds(r):
    for key, wall in (("posted", r["posted_ns"]), ("read", r["sample_ns"])):
        mono = wall - r[key + "_wall_gap_ns"]
        boot = mono + r[key + "_boot_gap_ns"]
        require(
            abs(wall - mono) < 3 * MS
            and abs(boot - mono) < MS
            and 0 < min(wall, mono, boot) <= max(wall, mono, boot) < 1300 * MS,
            key,
        )
    require(r["sample_ns"] - r["read_wall_gap_ns"] == r["age_ns"] < 1250 * MS, "age")
    v, posted, span = r["rtt_ns"], r["posted_ns"], r["server_span_ns"]
    require(0 < posted < v <= min(RTT, r["sample_ns"]) and 0 <= span <= v, "RTT")
    delay, disp = r["root_delay_q16"], r["root_dispersion_q16"]
    root = delay + 2 * disp
    require(
        1 <= r["stratum"] <= 14 and min(delay, disp) >= 0 and root < 131072, "source"
    )
    reserve = 3 * MS + (root * NS + 131071) // 131072
    x = r["t2_minus_t1_ns"]
    y = x + span
    lo, hi = y - v - reserve, x + reserve + 1
    c = (x + y - posted - v) // 2 - reserve
    d = (x + y + 3 - v) // 2 + reserve
    require(-NS <= lo <= c <= d <= hi <= NS and (lo > 0 or hi < 0), "offset")
    expected = {
        "lo_ns": lo,
        "center_low_ns": c,
        "center_high_ns": d,
        "hi_ns": hi,
        "reserve_ns": reserve,
        "uncertainty_ns": (hi - lo + 1) // 2,
        "slack_ns": v - span - posted,
        "rtt_margin_ns": RTT - v,
        "upper_margin_ns": NS - hi,
        "accepted": 1,
        "valid": 1,
        "failed": None,
    }
    for key, value in expected.items():
        require(r[key] == value, key)
    return lo, hi


def analyze(rows):
    try:
        return _pair(rows)
    except (KeyError, TypeError) as exc:
        raise ValueError("missing or malformed timing field") from exc


def _pair(rows):
    require([r["sample"] for r in rows] == [1, 2], "pair order")
    a, b = rows
    require(
        0 < a["warm_build_ticks"] <= a["warm_checked_ticks"]
        and 0 < 100 * a["preflight_dns_ticks"] < EDGE
        and all(
            b[k] is None
            for k in ("warm_build_ticks", "warm_checked_ticks", "preflight_dns_ticks")
        ),
        "preflight",
    )
    result = []
    for r in rows:
        connect, prep = stages(r)
        lo, hi = bounds(r)
        result.append(
            {
                "tcp_to_connect_ns": connect,
                "rtt_ns": r["rtt_ns"],
                "lo_ns": lo,
                "hi_ns": hi,
                "full_to_kernel_ns": r["full_to_kernel_ns"],
                "hypothetical_hi_from_prep_ns": hi + prep,
            }
        )
    overlap = min(r["hi_ns"] for r in result) - max(r["lo_ns"] for r in result)
    require(
        all(a[k] is None for k in ("overlap_ns", "post_read_gap_ns", "pair_accepted"))
        and b["post_read_gap_ns"] >= 2150 * MS
        and overlap > 0
        and overlap == b["overlap_ns"]
        and b["pair_accepted"] == 1,
        "pair",
    )
    return {"observations": result, "overlap_ns": overlap}


if __name__ == "__main__":
    print(json.dumps(analyze(read_pair()), indent=2))
