"""Reproduce the two PATHPAIR59 measurements from relative timings, offline."""

import json

from tools.clock_postpath57 import DOCS, breakdown
from tools.clock_public50 import require
from tools.clock_publiclive54 import analyze, read_pair

DATA = DOCS / "gb202-pathpair59-20261220.csv"


def intervals(r):
    """Use only the nested part of the edge. Read may start early, Write can overlap."""
    base = breakdown(r)
    require(
        r["t2_minus_t1_ns"] + r["server_span_ns"] - r["t3_minus_t4_ns"] == r["rtt_ns"],
        "T1 to kernel T4",
    )
    shift = r["queued_ns"] - r["rx_ns"]
    begin = r["bridge_frame_begin_ns"] + shift
    end = r["bridge_reply_first_ns"] + shift
    require(
        0
        <= r["q_to_admit_ns"]
        <= r["q_to_admitted_ns"]
        <= begin
        < end
        <= r["bridge_eof_ns"] + shift
        <= r["q_to_sent_ns"],
        "bridge admission",
    )
    names = (
        "first_end",
        "frame",
        "admit_start",
        "profile",
        "dns",
        "guard_start",
        "guard_end",
        "open",
        "sent",
        "reply",
        "reply_ok",
        "validated",
        "write_begin",
        "written",
    )
    ticks = [r[k + "_ticks"] for k in names]
    require(ticks == sorted(ticks), "edge order")
    edge = {
        left + "_to_" + right: (b - a) * 100
        for left, right, a, b in zip(
            names[:-1], names[1:], ticks[:-1], ticks[1:], strict=True
        )
    }
    write = edge.pop("write_begin_to_written")
    inside = sum(edge.values())
    require(inside <= base["bridge_ns"], "edge outside bridge")
    return {
        "rtt_ns": r["rtt_ns"],
        "t1_to_send_return_ns": r["posted_ns"],
        "read_after_kernel_ns": base["read_after_kernel_ns"],
        "q_to_frame_ns": begin,
        "bridge_admission_ns": r["q_to_admitted_ns"] - r["q_to_admit_ns"],
        "bridge_frame_write_ns": r["bridge_frame_end_ns"] - r["bridge_frame_begin_ns"],
        "bridge_ns": base["bridge_ns"],
        "bridge_first_to_eof_ns": r["bridge_eof_ns"] - r["bridge_reply_first_ns"],
        "edge_parts_ns": edge,
        "edge_first_to_write_ns": inside,
        "write_call_ns": write,
        "bridge_remainder_ns": base["bridge_ns"] - inside,
        "outside_bridge_ns": base["outside_bridge_ns"],
        "upper_margin_ns": r["upper_margin_ns"],
    }


def report(rows):
    # Reuse the original two-sample checks before using the additional timings.
    a = analyze(rows)
    return {"overlap_ns": a["overlap_ns"], "samples": [intervals(r) for r in rows]}


if __name__ == "__main__":
    print(json.dumps(report(read_pair(DATA)), indent=2))
