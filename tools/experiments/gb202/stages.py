"""Recompute NSTEP2 summaries from sanitized profile counts. No GPU or network."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from attempt_profile import timings

MAC = 1536 * 5120 * 4096


def parse_device(row):
    raw = ("\n".join(row["nstep2"]) + "\n").encode("ascii")
    return timings(raw, row["attempts"])


def mean(rows, field):
    n = sum(r["count"] for r in rows)
    if not n:
        raise ValueError("no matching attempts")
    return {f: sum(r[field][f] * r["count"] for r in rows) / n for f in rows[0][field]}


def summarize(devices):
    results = [parse_device(x) for x in devices]
    groups = [g for d in results for g in d["groups"]]
    result = {}
    for events in (False, True):
        for hit in (False, True):
            for rollover in (False, True):
                selected = [g for g in groups if (g["events"], g["hit"], g["rollover"]) ==
                            (events, hit, rollover)]
                if not selected:
                    continue
                key = ".".join(("sample" if events else "plain", "hit" if hit else "miss",
                                "first" if rollover else "other"))
                item = result[key] = {"n": sum(r["count"] for r in selected),
                                      "host_us": mean(selected, "mean_host_us"),
                                      "issue_us": mean(selected, "mean_issue_us")}
                if events:
                    item["stream_us"] = mean(selected, "mean_stream_us")
    return result


def shapes():
    for m, n in [(1536, 4096), (1536, 5120), (1536, 5888), (1536, 6016), (1536, 6144),
                 (3072, 6016), (1792, 5120), (2048, 4480)]:
        assert not m % 256 and not n % 128
        ctas = m * n // (128 * 128)
        mac = m * n * 4096
        yield [m, n, n//64, m//256, ctas, mac, mac / 497e6, ctas / (188 * 3)]


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text())
    if len(data["devices"]) != 4 or data["shape"] != [1536, 5120, 4096]:
        raise ValueError("expected four compact profiles")
    print(json.dumps({"per_device": [summarize([d]) for d in data["devices"]],
                      "all": summarize(data["devices"]), "geometry": list(shapes())},
                     indent=2, allow_nan=False))
