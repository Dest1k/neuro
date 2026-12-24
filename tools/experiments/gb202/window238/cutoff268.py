# SPDX-License-Identifier: MIT
"""Project closed, four-rank resume attempts to relative times only."""
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.cutoff_cost import cutoff_cost

ARCHIVES = ("b41", "b44", "b47", "b48", "b50", "b51")


def first_grant(report):
    """Use only the first post-fresh frame. Never award progress on a later frame."""
    start = report["fresh_begin_ns"]
    frames = report["frames"]
    i = next((i for i, f in enumerate(frames) if f["start_ns"] >= start), None)
    if not i or frames[i-1]["duty"] != [0]*4:
        raise ValueError("missing HOLD boundary")
    prior, current = frames[i-1], frames[i]
    if not prior["start_ns"] <= prior["end_ns"] <= start <= current["start_ns"] <= current["end_ns"]:
        raise ValueError("unexpected frame order")
    if current["duty"] == [0]*4:
        if any(f["duty"] != [0]*4 for f in frames[i:]):
            raise ValueError("ambiguous late grant")
        return None
    if current["duty"] != [1000]*4:
        raise ValueError("partial grant in full-HOLD comparison")
    end = current["end_ns"]
    if not start <= report["fresh_end_ns"] <= current["start_ns"]:
        raise ValueError("missing fresh completion")
    writes = current["writes"]
    if set(writes) != {"0","1","2","3"} or max(r[1] for r in writes.values()) != end:
        raise ValueError("missing final rank write")
    return dict(last_write_ns=end-start, after_fresh_ns=end-report["fresh_end_ns"],
                margin_200_ns=200_000_000-(end-start),
                margin_350_ns=350_000_000-(end-prior["start_ns"]))


def project(path):
    def load(name, pin=None):
        data = (path/name).read_bytes()
        if pin is not None and sha256(data).hexdigest() != pin:
            raise ValueError("archive digest mismatch")
        return json.loads(data)

    close = load("closed.json")
    worker = load("worker-closed.json")
    if not (close["spent"] and close["service_verified"] and close["slot_released"]
            and close["confirmed_exits"] == close["delivery"] == 2
            and not close["delivery_unknown"] and worker["operation"] == close["operation"]
            and worker["worker_restored"] and worker["remaining"] == 0):
        raise ValueError("incomplete closure")
    records = load("issue/observe.json", load("complete.json")["observed"])["data"]["records"]
    success = "success" in records
    pin = records["wstop"]["sha256"] if success else records["wabort"]["report"]
    r = load("worker-preserved/result.json", pin)
    if len(r["devices"]) != 4 or len(r["deliveries"]) != 2:
        raise ValueError("unexpected rank or delivery count")
    obs = records["success" if success else "worker-fault"]["fresh88_ns"]
    grant = first_grant(r)
    if success != (grant is not None):
        raise ValueError("different failure stage")
    row = dict(worker_sha256=sha256((path/"release/worker25.py").read_bytes()).hexdigest(),
               fresh26_ns=obs["end"]-obs["begin"],
               list_ns=obs["isolation_listed"]-obs["isolation_start"],
               match_ns=obs["isolation_end"]-obs["isolation_listed"],
               engine_ns=obs["status_after"]-obs["engine_start"],
               after_engine_ns=obs["isolation_end"]-obs["status_after"],
               margin_180_ns=180_000_000-(obs["end"]-obs["begin"]),
               positive=grant)
    if not success and "resume265" in r:
        row["incomplete"] = cutoff_cost(r["resume265"])
    if "publish_error" in r:
        row["publish_error_recorded_ns"] = r["publish_error"]["at_ns"]-r["fresh_begin_ns"]
    return row


if __name__ == "__main__":
    root = Path(sys.argv[1])
    print(json.dumps({tag: project(root/tag) for tag in ARCHIVES}, indent=2))
