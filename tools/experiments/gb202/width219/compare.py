# SPDX-License-Identifier: MIT
"""Compare already recovered and replayed width windows, preserving actual order."""
import json
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from summarize import summarize

# Only the two measured images. An average of 16 could also be partial
# issue on a wider image, so determine the limit independently.
WIDTH = {
    "4a397612d51a7e3ccb1fbd960624b9d0a91c00843ca5d23e700cad06f2d1bcaf": 16,
    "f1f27c69267f93f1f317d8b367e5ec1f3d838673453d956a8d0e94206d4f1560": 32,
}


def samples(trace, clock, start, end):
    """Retain whole GPU0 reads only. BOOTTIME base is the low clock offset."""
    base = trace[clock]
    margin = trace["uncertainty_ns"] if clock == "boot_ns" else 0
    return [row[2:] for row in trace["rows"]
            if start <= base + row[0]*1000 and base + row[1]*1000 + margin <= end]


def gpu0(trace, warm, content):
    if not trace:
        return None

    def summary(rows):
        return dict(n=len(rows), median_sm_mhz_mw_c_pct=list(map(statistics.median, zip(*rows))))

    begin = max(w["first_done_ns"] for w in warm.values()) + 10**10
    third = 20 * 10**9
    return dict(first=summary(samples(trace, "mono_ns", begin, begin+third)),
                last=summary(samples(trace, "mono_ns", begin+2*third, begin+3*third)),
                content=summary(samples(trace, "boot_ns", *content)))


def change(width16, width32):
    """Width 32 relative to 16. Bounds represent counter timing only."""
    a, b = width16["shared_minute_ths"], width32["shared_minute_ths"]
    if not (0 < a[0] <= a[1] and 0 < b[0] <= b[1]):
        raise ValueError("invalid work bounds")
    profile = ("elapsed_us", "claim_us", "batch_us", "outside_batch_and_claim_us")
    return dict(minute_pct=[100*(b[0]/a[1]-1), 100*(b[1]/a[0]-1)],
                loop_delta_us={k: width32["profile"][k]-width16["profile"][k] for k in profile},
                decode_pct=100*(width32["decode_intervals_per_second"] /
                                width16["decode_intervals_per_second"]-1),
                clients_delta_ms=width32["clients_ms"]-width16["clients_ms"])


def pair(first, second):
    order, legs, identities = [], {}, []
    for root in (first, second):
        out = summarize(root)
        data = json.loads((root / "measurements.json").read_bytes())
        worker = json.loads((root / "worker-preserved/result.json").read_bytes())
        records = json.loads((root / "issue/observe.json").read_bytes())["data"]["records"]
        clients = [records[f"client-{i}-exited"]["report"] for i in (1, 2)]
        if (not data["comparison_eligible"] or data["mode"] != "parallel"
                or any(c["http_status"] != 200 or not c["digest_match"] for c in clients)):
            raise ValueError("not a matched parallel workload")
        width = WIDTH.get(out["image"])
        if width != out["profile"]["completions_per_batch"] or width in order:
            raise ValueError("need one full profile of each width")
        order.append(width)
        identities.append((data["checks"], data["cache"]["series"], out["usage"],
                           out["cache"], out["body_order"], [c["profile_sha256"] for c in clients]))
        content = max(c["content_first_ns"] for c in clients), min(c["last_ns"] for c in clients)
        out["gpu0"] = gpu0(records["success"]["hardware"].get("gpu0_phase"),
                           worker["phases"][1]["workers"], content)
        out["clients_ms"] = data["parallel"]["elapsed_ns"] / 1e6
        legs[width] = out
    if identities[0] != identities[1]:
        raise ValueError("workload, check order or cache mismatch")
    return dict(order=order, legs=legs, width32_vs_16=change(legs[16], legs[32]))


if __name__ == "__main__":
    print(json.dumps(pair(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
