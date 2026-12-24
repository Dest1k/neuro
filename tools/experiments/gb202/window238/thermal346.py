# SPDX-License-Identifier: MIT
"""Project closed thermal evidence into a table with relative guest times only."""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

PIN = "e7957048a7e9795f4a86a5c393577864de87900b8bc11dc46c13c6367e6220e3"
LEDGER = "c232d2dd7c323a2bd5289054168971a98505897549c903705bfcec5a68f3bbee"
SLEEPS_NS = 3 * 700_000_000


def need(condition):
    if not condition:
        raise ValueError("inconsistent thermal archive")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def extract(folder):
    folder = folder.resolve(strict=True)
    root = folder.parent
    manifest = folder / "SHA256SUMS"
    need(digest(manifest) == PIN)
    for line in manifest.read_text().splitlines():
        pin, name = line.split("  ")
        need(digest(folder / name) == pin)
    index = json.loads((folder / "inputs.json").read_bytes())
    need(len(index) == 1937)
    for name, pin in index.items():
        path = root / name
        need(path.resolve() == path and path.is_relative_to(root) and digest(path) == pin)

    def get(name):
        need(name in index)
        return json.loads((root / name).read_bytes())

    records = (root.parents[2] / "ledger.jsonl").read_bytes().splitlines(keepends=True)[:435]
    need(sha256(b"".join(records)).hexdigest() == LEDGER)
    series = json.loads((folder / "authority.json").read_bytes())["root"]
    grants = {r["operation"] for r in map(json.loads, records)
              if r.get("issued") and r.get("assignment") == series}
    source = json.loads((folder / "thermal.json").read_bytes())["rows"]
    need(len(grants) == len(source) == 124)
    for item in source:
        case = item["id"]
        leg = case.lower() + "/"
        closed = get(leg + "closed.json")
        grants.remove(closed["operation"])
        need(closed["service_verified"] and closed["slot_released"] and closed["spent"])
        mode = item["observation"]
        row = dict(case=case, outcome=item["outcome"], requests=closed.get("model_requests"),
                   mode=mode, pair_first="", peaks="", phase_peak_c=None, fault_c=None, first_nvml_ns=None,
                   prior_first_ns=None, prior_last_ns=None, stock_lower_ns=None, stock_upper_ns=None)
        if item["stock"] == "phase_peak":
            stock = get(leg + "preserved/success.json")["hardware"]["phases"]["stock"]
            need(stock["peak"] == item["peak_c"] and stock["count"] > 0)
            row["phase_peak_c"] = stock["peak"]
        if item["stock"] == "fault_only":
            fault = get(leg + "preserved/aborted.json")["reason"][-1]["first"]
            need(fault["code"] == "thermal" and fault["phase"] == "stock")
            row["fault_c"] = fault.get("temp_c")
        if mode == "none":
            need(item["prior"] is None)
            yield row
            continue
        name = item["prior"]
        need(index[name] == item["source_sha256"])
        data = get(name)["data"]
        if mode == "single":
            if "boards" in data:
                values = [int((b.split(",") if isinstance(b, str) else b)[2]) for b in data["boards"]]
                need(len(values) == 4)
                peaks = [max(values)]
            else:
                peaks = [data["devices"]["peak"]]
        elif mode == "nvml":
            samples = [v[1] for v in data["samples"]]
            need(all(len(v[3]) == 4 for v in samples))
            peaks = [max(card[1] for card in v[3]) for v in samples[-4:]]
            row["first_nvml_ns"] = samples[0][1] - samples[0][0]
        else:
            need(mode == "smi4" and data["ok"] and data["devices"]["stock"] == 4)
            # Link successful pairs by the recorded digest, never by row adjacency.
            binding = get(leg + "binding.json")
            prior = binding["pair_ref"]
            if item["outcome"] == "ok" and prior is not None:
                source_leg = prior + "/"
                first_close = get(source_leg + "closed.json")
                need(first_close["proof"] == binding["pair_proof"] == index[source_leg + "success-evidence.json"])
                need({closed["leg"], first_close["leg"]} == {"A", "B"})
                for close in (first_close, closed):
                    need(close["comparison_eligible"] and close["delivery"] == close["confirmed_exits"] == 2)
                    need(close["model_requests"] == 2 and close["delivery_unknown"] is False)
                row["pair_first"] = prior.upper()
            peaks = data["series"]
            need(len(peaks) == 4)
            inc = Path(name).with_suffix(".inc").as_posix()
            need(inc in index)
            code = (root / inc).read_text()
            loop = " for _ in range(3):\n  time.sleep(0.7)\n  batch=boards()"
            need(code.index("probe['first']=gate()") < code.index(loop) < code.index("probe['last']=gate()"))
            cal = get(leg + "issue/calendar.json")["data"]
            end = cal["end"]
            first, last = data["first"]["at"], data["last"]["at"]
            need(first + SLEEPS_NS < last < cal["begin"] < end)
            row.update(prior_first_ns=first-end, prior_last_ns=last-end)
            obs = leg + "issue/observe.json"
            events = get(obs)["data"]["records"] if obs in index else {}
            if "guard-ready" in events and ("intent" in events or case == "A54"):
                lower = events["guard-ready"]["t"][1]
                upper = events["aborted" if case == "A54" else "intent"]["t"][1]
                need(end < lower < upper)
                need([lower-last, upper-first] == [round(v*1e9) for v in item["age_s"]])
                row.update(stock_lower_ns=lower-end, stock_upper_ns=upper-end)
            else:
                need("age_s" not in item)
        need(peaks == item["last4"] and peaks[-1] == item["last_c"])
        row["peaks"] = " ".join(map(str, peaks))
        yield row
    need(not grants)


def table(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def losses(rows, mode=None, trend=False):
    """Count only previously successful cases with both temperature observations."""
    if trend and mode not in ("nvml", "smi4"):
        raise ValueError("a trend requires one comparable series")
    groups = [[], [], []]
    for row in rows:
        if mode and row["mode"] != mode:
            continue
        if row["outcome"] != "ok" or not row["peaks"] or row["phase_peak_c"] in ("", None):
            continue
        values = list(map(int, row["peaks"].split()))
        for margin, excluded in enumerate(groups, 1):
            if values[-1] > 90-margin or (trend and values[-1] > values[0]):
                excluded.append(row["case"])
    return groups


def pair_losses(rows, trend=False):
    """Treat a completed pair as unavailable if either leg fails the extra rule."""
    eligible = {r["case"] for r in rows if r["mode"] == "smi4" and r["outcome"] == "ok"}
    pairs = [(r["pair_first"], r["case"]) for r in rows if r["pair_first"]]
    linked = {case for pair in pairs for case in pair}
    need(linked <= eligible and len(linked) == 2 * len(pairs))
    return [[pair for pair in pairs if set(pair).intersection(lost)]
            for lost in losses(rows, "smi4", trend)]


def ages(row, use_sleep_bound=False):
    """Return possible elapsed nanoseconds from fourth call to first stock check."""
    start = int(row["prior_first_ns"]) + (SLEEPS_NS if use_sleep_bound else 0)
    end = int(row["prior_last_ns"])
    lo, hi = int(row["stock_lower_ns"]), int(row["stock_upper_ns"])
    need(row["mode"] == "smi4" and start < end < 0 < lo < hi)
    return lo-end, hi-start


if __name__ == "__main__":
    sys.stdout.write(table(list(extract(Path(sys.argv[1])))))
