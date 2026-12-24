# SPDX-License-Identifier: MIT
"""Disjoint host spans from previously closed, replayed four-card windows."""
import hashlib
import json
from pathlib import Path
import sys

KEYS = set("0123")


def require(ok):
    if not ok:
        raise ValueError("inconsistent release timing")


def breakdown(w):
    """Time from the end of the held phase to the first result on each GPU.

    All inputs here are monotonic worker timestamps. The worker's request_end
    occurs *after* verifying HOLD. It is not the gateway's settled record.
    """
    hold, resumed = w["phases"][2:4]
    require((hold["name"], resumed["name"]) == ("warm_hold", "resume"))
    frame = w["frames"][resumed["frame"]]
    require(frame["duty"] == [1000] * 4)
    require(set(w["group_handoff_ns"]) == set(resumed["workers"]) == KEYS)
    last, checked = hold["last_ns"], hold["request_end_ns"]
    begin, end, grant = w["fresh_begin_ns"], w["fresh_end_ns"], frame["start_ns"]
    require(last < checked <= begin < end <= grant)
    after = []
    for k in sorted(KEYS):
        row = resumed["workers"][k]
        require(row["previous_done_ns"] == hold["workers"][k]["done_ns"])
        require(row["sequence"] == frame["sequences"][k])
        first = row["first_done_ns"]
        require(grant <= row["first_admitted_ns"] <= first)
        record = w["group_handoff_ns"][k]["first"]
        require((grant - checked, first - grant, first - checked) ==
                (record["settled_to_grant"], record["grant_to_first"], record["settled_to_first"]))
        after.append(first - grant)
    return dict(audit_ns=checked-last, until_fresh_ns=begin-checked, fresh_ns=end-begin,
                until_grant_ns=grant-end, grant_to_first_ns=after)


def extract(root):
    def read(name):
        return json.loads((root / (name + ".json")).read_bytes())
    closed, obs = read("closed"), read("measurements")
    require(closed["operation"] == obs["operation"] and closed["spent"] and closed["service_verified"])
    require(obs["success"] and obs["return_ok"] and obs["hardware_trial"])
    require(obs["delivery"] == 2 and not obs["delivery_unknown"])
    raw = (root / "worker-preserved/result.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == read("preserved/wstop")["sha256"])
    w = json.loads(raw)
    require(w["finished"] and w["hardware"]["released"] and w["hardware"]["absent"])
    require(w["group_handoff_ns"] == obs["handoff"]["group_handoff_ns"])
    return breakdown(w)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps({Path(p).name: extract(Path(p)) for p in sys.argv[1:]}, indent=2))
    else:
        samples = json.loads(Path(__file__).with_name("spans.json").read_bytes())
        for name, row in samples.items():
            first = row["grant_to_first_ns"]
            values = [row[k] for k in ("audit_ns", "until_fresh_ns", "fresh_ns", "until_grant_ns")]
            print(name, *(f"{v/1e6:.3f}" for v in [*values, min(first), max(first)]))
