"""Offline diagnostic for a serial CPU worker, idle-only grants and NDRAIN2.
No authorization or qualification output. All stamps on one monotonic ns clock.
"""

import itertools
import json
import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bench_resident_loopback import _NIF1_TTL_NS, _check_hold_ack
from drain_observation import checked_read
from fleet_drain import _commands, _ns, _record_bytes
from fleet_geometry import FleetGeometry
from verify_fleet_window import _progress

MIN_IDLE_NS = 350_000_000
GRID = FleetGeometry.select(panel_mode="compact").tiles_per_attempt


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def diagnose(data, raw, identity):
    """External binding (logical slot, PID, generation). Fail the whole slice on inconsistency."""
    device, pid, generation = identity
    k = str(device)
    need(
        _ns(device)
        and _ns(pid)
        and pid
        and generation is not None
        and all(_ns(x) for x in data["identity"][:2])
        and data["identity"] == list(identity),
        "wrong worker",
    )
    need(
        type(raw) is bytes
        and 0 < len(raw) <= 16 * 1024**2
        and raw.endswith(b"\n")
        and sha256(raw).hexdigest() == data["sha256"],
        "incomplete or changed stream",
    )
    frames, req, limit = data["frames"], data["drains"], data["through_ns"]
    commands = _commands(frames, 0, k)
    events, tiles = _record_bytes(raw, commands, generation=generation)
    samples = _progress(raw, {})
    need(_ns(limit) and frames[-1]["end_ns"] <= limit and samples, "missing horizon")
    # Only the three complete diagnostic record types, no inferred or rescaled counters.
    last_t = last_n = 0
    held_tiles = None
    for line in raw[:-1].split(b"\n"):
        tag, *v = line.split()
        need(
            b"\r" not in line and tag in (b"NDRAIN2", b"NPROG1", b"NRESUME1"),
            "wrong wire",
        )
        if tag == b"NRESUME1":
            # This single writer confirms the attempt before sampling progress.
            # A concurrent sampler would require its own ordering contract.
            need(held_tiles is None or last_n == held_tiles, "growth before completion")
            need(last_t <= int(v[1]), "completion out of order")
            need(int(v[1]) <= limit, "completion outside capture")
            last_t = int(v[1])
            held_tiles = None
            continue
        if tag == b"NDRAIN2":
            stamp, n = int(v[5]), int(v[6])
            held_tiles = n
        else:
            need(
                line.startswith(b"NPROG1 ")
                and all(x.isdigit() for x in v)
                and int(v[2]) in (0, 1000),
                "bad progress",
            )
            stamp, n = int(v[0]), int(v[1])
        need(
            last_t <= stamp <= limit and last_n <= n < 2**63 and n % GRID == 0,
            "counter or clock",
        )
        last_t, last_n = stamp, n

    seq = [f["sequences"][k] for f in frames]
    openings = [i for i, f in enumerate(frames) if f["reason"] == "request"]
    need(len(openings) == len(req) >= 2 and openings[0] > 0, "incomplete request chain")
    prev_write = None
    for i, f in enumerate(frames):
        s = seq[i]
        lo, hi = f["writes"][k]
        need(
            set(f["sequences"]) == set(f["writes"]) == {k}
            and len(f["duty"]) == 1
            and _ns(lo)
            and _ns(hi)
            and f["start_ns"] <= lo <= hi <= f["end_ns"],
            "wrong projection",
        )
        need(
            prev_write is None or hi - prev_write < _NIF1_TTL_NS, "uncovered heartbeat"
        )
        prev_write = lo
        if commands[s][2] and s in events:
            need(events[s][1] >= lo, "wrong resume provenance")
        if commands[s][2] == 0 and s in events:
            _check_hold_ack(f, k, events[s][0], events[s][-1])
    need(limit - prev_write < _NIF1_TTL_NS, "uncovered tail")
    warm = [s for s in seq[: openings[0]] if commands[s][2] and s in events]
    need(
        warm
        and events[warm[0]][2] == 0
        and events[warm[-1]][0] <= req[0]["request_in_ns"],
        "unbound prior work",
    )

    rows, spans = [], []
    for j, (i, d) in enumerate(zip(openings, req, strict=True)):
        s = seq[i]
        a, e = d["request_in_ns"], d["request_end_ns"]
        nxt = req[j + 1]["request_in_ns"] if j + 1 < len(req) else None
        stop = openings[j + 1] if nxt is not None else len(frames)
        until = nxt if nxt is not None else limit
        need(
            _ns(d["epoch"])
            and d["epoch"] > 0
            and (not j or d["epoch"] == req[j - 1]["epoch"] + 1)
            and d["sequences"] == frames[i]["sequences"]
            and not commands[s][2]
            and _ns(a)
            and _ns(e)
            and _ns(until)
            and frames[i - 1]["end_ns"]
            <= a
            <= frames[i]["start_ns"]
            <= frames[i]["end_ns"]
            <= e
            <= until,
            "request binding",
        )
        need(s in tiles, f"missing required ACK {s}, observed {sorted(tiles)}")
        seen, admit, submit, done, ack = events[s]
        read = checked_read(raw, d["reads"].get(k), s, max(ack, frames[i]["end_ns"]), e)
        if not j:
            need(
                done >= events[warm[-1]][0] > 0
                and tiles[s] >= GRID
                and any(
                    done <= t < a and n == tiles[s] and u == 1000 for t, n, u in samples
                ),
                "prior counter",
            )
        segment = seq[i:stop]
        grants = [q for q in segment if commands[q][2]]
        for m, q in enumerate(segment, i):
            f = frames[m]
            need(
                _ns(f["epoch"]) and f["epoch"] == d["epoch"] and f["end_ns"] <= until,
                "crossed ingress",
            )
            if commands[q][2]:
                need(
                    commands[q][2] == 1000
                    and f["reason"] == "idle"
                    and f["start_ns"] >= e + MIN_IDLE_NS,
                    "invalid idle grant",
                )
            else:
                need(not grants or q < grants[0], "extra transition inside gap")
        first = grants[0] if grants else None
        edge = frames[i + first - s]["writes"][k][0] if grants else until
        published = commands[first][0] if grants else None
        need(
            all(events[q][-1] <= edge for q in segment if q in tiles), "ACK beyond edge"
        )
        row = {
            "epoch": d["epoch"],
            "arrive_ns": a,
            "end_ns": e,
            "next_arrive_ns": nxt,
            "gap_ns": None if nxt is None else nxt - e,
            "required_seq": s,
            "observed_seq": s,
            "seen_ns": seen,
            "ack_ns": ack,
            "read_ns": read,
            "ack_tiles": tiles[s],
            "previous_done_ns": done,
            "previous_admit_ns": admit,
            "previous_submit_ns": submit,
            "first_grant_seq": first,
            "grant_ns": published,
            "grant_write_ns": edge if grants else None,
            "grant_from_end_ns": published - e if grants else None,
            "resume_seq": None,
            "done_ns": None,
            "done_from_end_ns": None,
            "state": "open" if nxt is None else "no_grant",
        }
        rows.append(row)
        # One plateau across all intervening arrivals. Do not lose [arrive2,ACK2).
        if not j or rows[-2]["first_grant_seq"] is not None:
            anchor, begin = ack, i
        if grants or nxt is None:
            # Renewals need not all be acknowledged, but bound any unsupported stretch.
            renewals = [q for q in seq[begin:stop] if q in tiles]
            edges = [events[q][-1] for q in renewals[1:]] + [edge]
            need(
                all(
                    t - commands[q][0] < _NIF1_TTL_NS
                    for q, t in zip(renewals, edges, strict=True)
                ),
                "uncovered acknowledged HOLD",
            )
            held = [
                (t, n, u)
                for t, n, u in samples
                if anchor <= t and (t < edge or (not grants and t == limit))
            ]
            times = [anchor] + [t for t, _, _ in held] + [edge]
            longest = max(b - a for a, b in itertools.pairwise(times))
            need(len(held) >= 2 and longest <= 200_000_000, "missing HOLD coverage")
            need(
                all(n == tiles[s] and u == 0 for _, n, u in held),
                "activity or loss inside HOLD",
            )
            spans.append(
                {
                    "ack_ns": anchor,
                    "until_ns": edge,
                    "tiles": tiles[s],
                    "observed_seqs": renewals,
                    "samples": len(held),
                    "max_gap_ns": longest,
                }
            )
        if not grants:
            continue
        # A renewal may carry the first completion. A later window never supplies it.
        resume = [q for q in grants if q in events]
        need(len(resume) <= 1, "multiple resumes")
        # Credit ends strictly before the next arrival. Consistency must extend
        # through the next HOLD snapshot, or the inclusive end of the capture.
        bound = limit
        if nxt is not None:
            next_seq = seq[stop]
            need(
                next_seq in tiles,
                f"missing required ACK {next_seq}, observed {sorted(tiles)}",
            )
            bound = events[next_seq][-1]
            row["state"] = "grant_no_completion"
        active = [(t, n, u) for t, n, u in samples if edge <= t <= bound]
        if resume:
            (q,) = resume
            finish, start, prior = events[q]
            need(prior == done and start <= finish <= limit, "wrong resume provenance")
            row["resume_seq"] = q
            need(
                all(n == tiles[s] for t, n, _ in active if t < finish),
                "growth before completion",
            )
            if nxt is None or finish >= nxt:
                if nxt is not None:
                    need(
                        tiles[next_seq] > tiles[s], "completion without counter growth"
                    )
                row["uncredited_done_ns"] = finish
                continue
            need(
                any(
                    finish <= t < nxt and n > tiles[s] and u == 1000
                    for t, n, u in active
                ),
                "no matching in-gap progress",
            )
            row.update(
                state="returned",
                done_ns=finish,
                done_from_end_ns=finish - e,
                admit_ns=start,
                grant_to_done_ns=finish - published,
            )
        else:
            need(all(n == tiles[s] for _, n, _ in active), "growth without completion")
    return {"identity": list(identity), "windows": rows, "holds": spans}


def read_record(raw, end, received):
    line = raw[raw.rfind(b"\n", 0, end - 1) + 1 : end]
    return {
        "end_offset": end,
        "read_ns": received,
        "line_sha256": sha256(line).hexdigest(),
    }


def load(path):
    """Adapt only the synthetic command tape. Rebuild read hashes using offsets."""
    identity = json.loads((path / "identity.json").read_bytes())
    raw = (path / "events.txt").read_bytes()
    rows, frames = [], []
    data = {"frames": frames, "drains": rows, "sha256": sha256(raw).hexdigest()}
    for line in (path / "timing.txt").read_text().splitlines():
        tag, *v = line.split()
        if tag == "pid":
            data["identity"] = [0, int(v[0]), identity[2]]
        elif tag == "arrive":
            rows.append({"epoch": len(rows) + 1, "request_in_ns": int(v[0])})
        elif tag == "end":
            rows[-1]["request_end_ns"] = int(v[0])
        elif tag == "through":
            data["through_ns"] = int(v[0])
        else:
            need(tag == "frame", "bad frame record")
            reason = v[0]
            seq, duty, a, lo, hi, b, read, end = map(int, v[1:])
            if reason == "startup":
                need(seq == 1 and not duty, "wrong startup command")
                continue
            frames.append(
                {
                    "start_ns": a,
                    "end_ns": b,
                    "writes": {"0": [lo, hi]},
                    "epoch": len(rows),
                    "reason": reason,
                    "sequences": {"0": seq},
                    "duty": [duty],
                }
            )
            if reason == "request":
                rows[-1].update(
                    sequences={"0": seq}, reads={"0": read_record(raw, end, read)}
                )
    return data, raw, identity


if __name__ == "__main__":
    print(json.dumps(diagnose(*load(Path(sys.argv[1]))), indent=2, sort_keys=True))
