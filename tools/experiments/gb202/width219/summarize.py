# SPDX-License-Identifier: MIT
"""Aggregate one locally verified, replayed diagnostic window. No raw timestamps."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "profile212"))
from matched import minute


def profile_costs(p):
    """Use summed durations over summed volume, never a mean of per-card ratios."""
    cards = p["cards"]
    def calls(name):
        return sum(card["timers"][name]["calls"] for card in cards)

    volume = sum(c["completed"] for c in cards)
    if volume != p["completed"] or not calls("run_batch"):
        raise ValueError("no consistent batch comparison")
    by_stage = p["disjoint_us"]
    inside = p["inclusive_us"]
    return dict(
        completions=volume, batches=calls("run_batch"),
        completions_per_batch=volume / calls("run_batch"),
        rewrites=calls("rewrite"), panel_calls=calls("panel"),
        elapsed_us=p["wall_us"], claim_us=by_stage["claim"],
        batch_us=by_stage["run_batch"],
        outside_batch_and_claim_us=sum(v for k, v in by_stage.items()
                                       if k not in ("claim", "run_batch")),
        nested_us={k: inside[k] for k in ("rewrite", "file_sync", "directory_sync",
                                         "panel", "prepare_zero_b", "batch_enqueue",
                                         "batch_sync", "noise_enqueue", "fullk_enqueue")},
    )


def summarize(root):
    def read(name):
        return json.loads((root / (name + ".json")).read_bytes())

    close, obs = read("closed"), read("measurements")
    if (close["operation"] != obs["operation"] or not close["service_verified"]
            or not obs["success"] or obs["delivery_unknown"] or obs["delivery"] != 2):
        raise ValueError("expected a successful closed two-request window")
    m = minute(root, profile=True)
    records = read("issue/observe")["data"]["records"]
    timeline = obs["parallel"]["marks_ns"]
    group = obs["handoff"]["group_handoff_ns"]
    proofs = obs["handoff"]["proof"]
    if set(group) != set("0123") or proofs != records["wresume"]["proof"]:
        raise ValueError("inconsistent group evidence")
    settled = records["settled"]["t"][1]
    first = [proofs[str(k)]["first_done_ns"] for k in range(4)]
    if not obs["finish_ns"] <= settled <= min(first):
        raise ValueError("inconsistent resumption")
    return dict(
        image=m["image"], shared_minute_ths=m["ths"], profile=profile_costs(m["profile"]),
        mode=obs["mode"], usage=obs["usage"], cache=obs["cache"]["cached_tokens"],
        body_order=sorted((1, 2), key=lambda k: timeline[k-1]["body"]),
        body_skew_ms=abs(timeline[0]["body"] - timeline[1]["body"]) / 1e6,
        client_first_ms=[row["content_first"] / 1e6 for row in obs["client_ns"]],
        client_finish_ms=[row["finish"] / 1e6 for row in obs["client_ns"]],
        decode_intervals_per_second=obs["engine"]["decode_intervals_per_second"],
        hold_to_last_ack_ms=[max(g["to_ack_ns"][i] for g in group.values()) / 1e6
                             for i in range(2)],
        finish_to_settled_ms=(settled - obs["finish_ns"]) / 1e6,
        settled_to_first_ms=[(v - settled) / 1e6 for v in first],
        finish_to_first_ms=[(v - obs["finish_ns"]) / 1e6 for v in first],
        access_s=obs["events_ns"]["access"] / 1e9,
        restored_s=obs["events_ns"]["restored"] / 1e9,
    )


if __name__ == "__main__":
    print(json.dumps([summarize(Path(arg)) for arg in sys.argv[1:]], indent=2))
