"""Reproduce the geometry1 diagnostic from anonymized mirrored means (no CUDA)."""
import json
from pathlib import Path
import sys
import math

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from analyze_gb202_probe import CASES, FULL, LAST, K, summarize


def replay(record):
    if (record["scope"] != "revoked_no_exit_status" or record["qualified"] is not False
            or record["returncode"] is not None or len(record["shapes"]) != len(CASES)
            or (record["pairs"], record["reps"], record["sm_count"]) != (10, 16, 188)):
        raise ValueError("not the geometry1 diagnostic")
    if set(record["kernels"]) != {FULL, LAST}:
        raise ValueError("incomplete kernel set")
    panels, elapsed = [], []
    for (m, n, _), row in zip(CASES, record["shapes"]):
        if (row["m"], row["n"]) != (m, n):
            raise ValueError("unexpected panel order")
        panel = dict(m=m, n=n, ctas=(m // 128) * (n // 128), mac_per_panel=m * n * K)
        times = row["mirrored_us_per_panel"]
        if set(times) != {FULL, LAST} or any(
                len(seq) != 10 or not all(type(us) in (float, int) and 0 < us < math.inf for us in seq)
                for seq in times.values()):
            raise ValueError("incomplete mirrored measurements")
        panels.append(panel)
        elapsed.append(times)
    return summarize(panels, elapsed, 10, 16, 188, record["kernels"])


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[3] / "docs" / "gb202-geometry-20261218.json"
    result = replay(json.loads(path.read_bytes()))
    print("Diagnostic only. Series revoked, external exit status missing.")
    print("M N | us last/full | full TMAC/s | relative % (median, min, max) | transcript overhead %")
    for row in result["shapes"]:
        full, last = (row["variants"][k] for k in (FULL, LAST))
        ratios = full["rate_ratio_to_1536x5120"]
        pct = [100 * (ratios[k] - 1) for k in ("median", "min", "max")]
        print(row["m"], row["n"], "|", round(last["us_per_panel"]["median"], 3),
              round(full["us_per_panel"]["median"], 3), "|", round(full["kernel_tmac_s"]["median"], 3),
              "|", *(round(x, 3) for x in pct), "|", round(row["transcript_time_overhead_pct"]["median"], 3))
