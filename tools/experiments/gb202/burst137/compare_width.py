# SPDX-License-Identifier: MIT
"""Compare two closed BURST137 trials with opposite width orders. Read-only."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
trace = runpy.run_path(str(HERE / "verify.py"))
journal = runpy.run_path(str(HERE / "journal_pair.py"))
need = journal["need"]
MANIFEST = "e540800c82f67f871040bd6e2d856293d287aa245977419ad2e8381877b42b54"
CANDIDATES = (2, 4, 8, 16)


def measured(folder, order, b3):
    """Use operator-verified ledger and archive copies, recheck trace and journal contents."""
    folder = Path(folder)

    def read(name, digest=None):
        data = (folder / name).read_bytes()
        if digest is not None:
            need(sha256(data).hexdigest() == digest, f"changed {name}")
        return json.loads(data, object_pairs_hook=trace["base"]["record"])

    end = read("closed.json")
    returned = read("worker-closed.json")
    need(end["service_verified"] and end["slot_released"] and end["spent"]
         and end["comparison_eligible"] is True and end["hardware_trial"] is True
         and returned["worker_restored"] and returned["remaining"] == 0
         and read("worker-retire/returned.json", returned["proof"])["ok"], "incomplete return")
    cert = read("success-evidence.json", end["proof"])
    delivery = read("delivery.json")["receipt"]
    bind = read("binding.json", delivery["binding"])
    need(end["operation"] == returned["operation"] == cert["operation"] ==
         delivery["operation"] == bind["operation"] and
         bind["generation"] == delivery["generation"] == cert["generation"]
         and cert["version"] == end["version"] == bind["version"], "different operations")
    need(delivery["pin"] == MANIFEST and bind["ranks"] == [0] and bind["leg"] == "X"
         and bind["probe"] == "offline-burst137" and cert["success"] and cert["return_ok"]
         and cert["comparison_eligible"] is True and not cert["model_requests"]
         and cert["accounting"]["control_delivered"] == 0, "wrong measurement")
    r = read("preserved/probe.json", cert["probe_sha256"])["result"]
    need(r["status"] == cert["probe_status"] == "ok" and r["rc"] == cert["probe_rc"] == 0
         and r["launched"] and r["released"] and r["group_empty"] and r["observed"] >= 2
         and r["hardware"]["released"] and r["hardware"]["absent"]
         and r["hardware"]["pid"] == r["pid"] and r["pid"] != r["ppid"]
         and bind["widths"] == cert["widths"] == r["widths"] == order, "unconfirmed probe")
    raw = r["raw"].encode("ascii")
    need(sha256(raw).hexdigest() == r["out"] and r["err"] == sha256(b"").hexdigest(),
         "worker output mismatch")
    stats = trace["check"](raw, widths=order, pid=r["pid"], start_ns=r["start_ns"],
                           end_ns=r["end_ns"], contexts=r["ctx"].encode("ascii").splitlines(True))
    need(stats == r["report"] == cert["report"], "different reduction")
    need(set(r["journals"]) == set(journal["NAMES"]), "incomplete journals")
    with tempfile.TemporaryDirectory() as name:
        for key in journal["NAMES"]:
            (Path(name) / key).write_bytes(bytes.fromhex(r["journals"][key]))
        need(journal["verify"](name, b3)["sha256"] == cert["frames"], "different journals")
    return dict(operation=end["operation"], generation=bind["generation"], report=stats)


def compare(forward, reverse):
    """Split the paired wall-time difference. Never count replays as unique work."""
    need(forward["operation"] != reverse["operation"] and
         forward["generation"] != reverse["generation"], "duplicate window")
    width = forward["report"]["second"]["width"]
    need(type(width) is int and width in CANDIDATES, "unbound candidate width")
    rows = []
    for case, order in ((forward, [1, width]), (reverse, [width, 1])):
        rpt = case["report"]
        actual = [rpt[k]["width"] for k in ("first", "second")]
        need(rpt["backend"] == "sm120" and all(type(w) is int for w in actual) and actual == order,
             "expected two reciprocal hardware windows")
        arms = {rpt[k]["width"]: rpt[k] for k in ("first", "second")}
        for arm in arms.values():
            total, scan = arm["timed_ns"], arm["scan_wall_ns"]
            need(0 < scan <= total and arm["outside_scan_ns"] == total - scan and
                 arm["local_th_s"] == trace["HASHES"] / (1000 * total), "timing mismatch")
        one, candidate = arms[1], arms[width]
        saved = {k: one[k] - candidate[k] for k in ("timed_ns", "scan_wall_ns", "outside_scan_ns")}
        rows.append(dict(order=order, saved_ns=saved,
                         local_gain_pct=100 * saved["timed_ns"] / candidate["timed_ns"],
                         width1=one, **{f"width{width}": candidate}))
    a, b = [row["saved_ns"]["timed_ns"] for row in rows]
    return dict(rows=rows, mean_saved_ns=(a+b)/2, same_direction=a*b > 0,
                completed_per_timed_arm=32, pool_credit_measured=False)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forward")
    parser.add_argument("reverse")
    parser.add_argument("helper")
    parser.add_argument("--width", choices=CANDIDATES, default=2, type=int)
    args = parser.parse_args()
    digest = journal["checksum"](args.helper)
    print(json.dumps(compare(measured(args.forward, [1, args.width], digest),
                             measured(args.reverse, [args.width, 1], digest)),
                     sort_keys=True, allow_nan=False))
