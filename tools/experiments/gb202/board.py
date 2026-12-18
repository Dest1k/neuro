"""Recompute the aggregate GB202 tables from seven private, pinned archives.

Only Python's standard library is needed. No device, miner or network access.
Output contains aggregate values, never process details or raw observations.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
from statistics import mean, median


SHA256 = {
    "idle1": "7b7c4b25dcc8b43ec8f9680a58dae82c138e68fd6b1a25ba3227e399ff1dd9f3",
    "idle2": "d3c5992cd9e49fa8a46e285165bf84f0aa8445c6b0764f432506cbea5f4cc733",
    "idle3": "75733822e5ecc0fa848443987faa0af121ee66129998c1a8b4669be497061c8e",
    "kit3-proof": "3295b592645c2cecd46754eb2b7f601aad0dad549b32e0e97233dfa4ae64585a",
    "quad1-proof": "133fec31d62d1c1d8fb436ef3ccef164df3ad41ce67c0ff3914a71d8191745ad",
    "profile1-proof": "4a0dd9755424fe2d6fa13287454e0f4ec049f6132d6df031877875ec190b1eb7",
    "res1-proof": "763c4a85f1cc831739fa970569ff16ddef32975784d568d8f1379a181dc23fe4",
}
MACS = 8 * 16 * 4096
TILES = 1536 * 5120 // (8 * 16)


def require(ok):
    if not ok:
        raise ValueError("archive or measurement invariant failed")


def archive(root, name):
    path = root / (name + ".json")
    require(path.is_file() and not path.is_symlink())
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SHA256[name])
    return json.loads(raw)


def embedded(data, name):
    field = data["files"][name]
    raw = base64.b64decode(field["data"], validate=True)
    require(hashlib.sha256(raw).hexdigest() == field["sha"])
    return raw


def select(data, stage):
    if stage is None:
        require(data["error"] is None)
        return data["rows"]
    meta = data["jobs"][stage]["meta"]
    require(meta["rc"] == 0)
    a, b = meta["start"][1], meta["end"][1]
    return [r for r in data["trace"] if 2*a <= r[0] + r[1] < 2*b]


def board0(*windows):
    # Doubled scan midpoints avoid rounding absolute timestamps. Never
    # bridge idle windows or extrapolate to the command edges.
    samples, gaps, integrals = [], [], [0, 0]
    for rows in windows:
        require(len(rows) >= 2)
        previous = None
        for start, end, _, cards in rows:
            require(0 <= start <= end and len(cards) == 4)
            card = cards[0]
            free, temp, mw, util, flags = card
            require(all(type(v) is int and 0 <= v < 2**32-1 for v in card))
            require(util <= 100 and not flags & ~96)
            stamp = start + end
            if previous is not None:
                last_end, last_stamp, last_card = previous
                gap = stamp - last_stamp
                require(start >= last_end and 0 < gap <= 2_000_000_000)
                gaps.append(gap)
                for i in (0, 1):
                    integrals[i] += (last_card[2+i] + card[2+i]) * gap
            samples.append(card)
            previous = end, stamp, card
    span = sum(gaps)
    free, temp, power, util, flags = zip(*samples)
    return dict(n=len(samples), seconds=span / 2e9,
                step_median_ms=median(gaps) / 2e6, step_max_ms=max(gaps) / 2e6,
                util_pct=integrals[1] / (2*span), sample_mean_pct=mean(util),
                util_min_pct=min(util), util_max_pct=max(util), zero_samples=util.count(0),
                mean_w=integrals[0] / (2000*span), wh=integrals[0] / (4e12*3600),
                peak_c=max(temp), thermal=any(flags), min_free_mib=min(free))


def samples(data, result, device, timed):
    worker = result["workers"][str(device)]
    require(worker["exit"] == 0 and worker["error"] is None)
    prog, hits = [], []
    for line in embedded(data, f"{device}/output").splitlines():
        if line.startswith(b"NPROG"):
            prefix, stamp, count, duty = line.split()
            t, c, d = int(stamp), int(count), int(duty)
            require(prefix == b"NPROG1" and c >= 0 and c % TILES == 0)
            require(not prog or (0 < t - prog[-1][0] <= 250_000_000 and c >= prog[-1][1]))
            prog.append((t, c, d))
        elif line.startswith(b"NHIT"):
            prefix, *fields = line.split()
            times = list(map(int, fields))
            require(prefix == b"NHIT1" and len(times) == 7 and times == sorted(times))
            require(not hits or hits[-1][-1] <= times[0])
            hits.append(times)
    counts = worker["counters"]
    require(prog and prog[-1][1] == counts[2] == counts[1]*TILES)
    require(counts[3] == counts[4] == counts[5] == len(worker["receipts"]))
    require(len(hits) == (counts[3] if timed else 0))
    return prog, hits


def slice_phase(phase, prog, hits):
    a, b = phase["first_ns"], phase["last_ns"]
    require(a == max(w["first_done_ns"] for w in phase["workers"].values()))
    points = [(t, c, d) for t, c, d in prog if a <= t <= b]
    require(len(points) >= 2 and all(d == 1000 for _, _, d in points))
    start, initial, _ = points[0]
    stop, final, _ = points[-1]
    require(start-a <= 250_000_000 and b-stop <= 250_000_000)
    # NHIT1 stages match tools/fleet_hit_timing.py. Clip both edges,
    # including work that began before the first retained progress sample.
    def overlap(i):
        return sum(max(0, min(stop, h[i+1]) - max(start, h[i])) for h in hits)

    return dict(points=len(points), window_ns=b-a, elapsed_ns=stop-start,
                tiles=final-initial, proof_ns=overlap(1), verify_ns=overlap(2))


def aggregate(slices, timed):
    total = {k: sum(row[k] for row in slices) for k in slices[0]}
    elapsed = total["elapsed_ns"]
    out = dict(points=total["points"], seconds=elapsed/1e9, window_s=total["window_ns"]/1e9,
               tiles=total["tiles"], th_s=total["tiles"]*MACS/(elapsed*1000),
               coverage_pct=100*elapsed/total["window_ns"])
    for k in ("proof", "verify"):
        out[k+"_ms"] = total[k+"_ns"]/1e6 if timed else None
        out[k+"_pct"] = 100*total[k+"_ns"]/elapsed if timed else None
    if timed:
        require(total["proof_ns"] + total["verify_ns"] <= elapsed)
        out["combined_pct"] = out["proof_pct"] + out["verify_pct"]
    return out


def resume(data, cycles, timed):
    result = json.loads(embedded(data, "result.json"))
    check = data["jobs"]["verify"]["r"]
    require(result["finished"] and result["cycles"] == cycles and result["synthetic_arrivals"])
    require(result.get("attempt_timing", False) is timed and check["proof_ok"])
    require(check["verified"] == sum(len(w["receipts"]) for w in result["workers"].values()))
    require([result[k] for k in ("rows", "cols", "K", "tile_rows", "tile_cols")]
            == [1536, 5120, 4096, 8, 16])
    phases = [p for p in result["phases"] if p["name"] == "resume"]
    require(len(phases) == cycles and all(x["last_ns"] < y["first_ns"]
                                          for x, y in zip(phases, phases[1:])))
    cards = []
    for i in range(4):
        prog, hits = samples(data, result, i, timed)
        cards.append([slice_phase(p, prog, hits) for p in phases])
    return dict(qualified=check["qualified"], verified=check["verified"],
                measurement_valid=check["measurement_valid"], timing_ok=check.get("timing_ok"),
                per_board=[aggregate(c, timed) for c in cards],
                board0_by_phase=[aggregate([p], timed) for p in cards[0]],
                per_device_weighted=aggregate([p for c in cards for p in c], timed))


def summarize(root):
    data = {k: archive(root, k) for k in SHA256}
    idle = [data[k] for k in ("idle1", "idle2", "idle3")]
    windows = [select(x, None) for x in idle]
    rates = [[rate for _, _, i, rate in x["log"]["gpu"] if i == 0] for x in idle]
    require(all(len(s) == 2 for s in rates))
    base = mean(r for s in rates for r in s)
    boards = {f"idle{i}": dict(board0(w), reported_th_s=mean(s))
              for i, (w, s) in enumerate(zip(windows, rates), 1)}
    boards["idle"] = dict(board0(*windows), reported_th_s=base, nominal_less_2pct=base*0.98)
    for name, stage in (("kit3", "rate0"), ("quad1", "rate0"), ("quad1", "wide0"),
                        ("profile1", "res"), ("res1", "res")):
        x = data[name+"-proof"]
        item = boards[name+"."+stage] = board0(select(x, stage))
        if stage != "res":
            report = x["jobs"][stage]["r"]
            require(report["device"] == 0 and not report["pool_acceptance_checked"])
            sample, = report["samples"]
            for row, key, time_key in ((sample, "job", "job_seconds"),
                                       (sample["steady"], "steady", "seconds")):
                rate = row["checked_tiles"]*MACS / (row[time_key]*1e12)
                require(abs(rate - row["th_s"]) < 1e-8)
                item[key] = dict(th_s=rate, seconds=row[time_key], pct_of_srb=100*rate/base,
                                 pct_of_srb_less_2pct=100*rate/(base*0.98))
    report = dict(board0=boards)
    q = boards["quad1.rate0"]
    report["quad0_power_pct_of_srb"] = 100*q["mean_w"]/boards["idle"]["mean_w"]
    for run, key, cycles in (("profile", "profile1-proof", 8), ("res1", "res1-proof", 5)):
        section = resume(data[key], cycles, run == "profile")
        speed = section["per_board"][0]["th_s"]
        section["board0_pct_of_quad_steady"] = 100*speed/q["steady"]["th_s"]
        report[run] = section
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_directory", type=Path)
    print(json.dumps(summarize(parser.parse_args().archive_directory), indent=2, allow_nan=False))
