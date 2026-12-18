"""Replay the four serial GAPWIRE1 CPU simulators. No live controls or qualification."""

import itertools
import json
import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.gb202.gapcover import GRID, MIN_IDLE_NS, diagnose, need
from fleet_drain import _ns

SLOTS = (0, 1, 2, 3)
KEYS = {str(i) for i in SLOTS}


def load(root):
    group = json.loads((root / "group.json").read_bytes())
    sources = {}
    for k in KEYS:
        path = root / k
        sources[k] = (
            json.loads((path / "child.json").read_bytes()),
            (path / "input.nif1").read_bytes(),
            (path / "output").read_bytes(),
            (path / "stderr").read_bytes(),
        )
    return group, sources


def ordered(*stamps):
    return all(map(_ns, stamps)) and list(stamps) == sorted(stamps)


def check_group(g):
    frames, drains = g["frames"], g["drains"]
    need(
        g["scope"] == "synthetic CPU, no admission"
        and g["finished"] is True
        and g["closed"] is True,
        "unfinished CPU capture",
    )
    need(
        tuple(g["devices"]) == SLOTS
        and all(map(_ns, g["devices"]))
        and set(g["workers"]) == set(g["lengths"]) == KEYS,
        "wrong fleet",
    )
    for field in ("pid", "generation", "sha256"):
        need(
            len({w[field] for w in g["workers"].values()}) == 4,
            "duplicate worker identity or stream",
        )
    need(
        ordered(
            g["begin_ns"],
            frames[0]["start_ns"],
            frames[-1]["end_ns"],
            g["through_ns"],
            g["pipe_shutdown_ns"],
            g["pipes_closed_ns"],
        )
        and g["through_ns"] < g["pipe_shutdown_ns"],
        "invalid capture horizon",
    )
    requests = []
    grants = []
    for seq, f in enumerate(frames, 2):
        need(
            set(f["writes"]) == set(f["sequences"]) == KEYS
            and set(f["sequences"].values()) == {seq},
            "incomplete broadcast",
        )
        times = [t for i in SLOTS for t in f["writes"][str(i)]]
        need(
            len(times) == 8 and ordered(f["start_ns"], *times, f["end_ns"]),
            "unordered writes",
        )
        if f["reason"] == "request":
            requests.append(f)
        if f["reason"] == "idle":
            grants.append(f)
        need(
            f["reason"] in ("request", "idle-check", "idle")
            and _ns(f["epoch"])
            and f["epoch"] == len(requests)
            and f["duty"] == [1000 if f["reason"] == "idle" else 0] * 4,
            "wrong epoch or duty",
        )
    need(
        len(requests) == len(drains) == 4 and [f["epoch"] for f in grants] == [0, 3],
        "wrong scenario",
    )
    for j, (d, f) in enumerate(zip(drains, requests, strict=True), 1):
        need(
            d["epoch"] == j
            and d["sequences"] == f["sequences"]
            and set(d["reads"]) == KEYS,
            "wrong request binding",
        )
        need(
            ordered(
                d["request_in_ns"],
                f["start_ns"],
                f["end_ns"],
                d["observe_begin_ns"],
                d["observe_end_ns"],
                d["end_begin_ns"],
                d["request_end_ns"],
            ),
            "wrong observation interval",
        )
        for r in d["reads"].values():
            need(
                ordered(d["observe_begin_ns"], r["read_ns"], d["observe_end_ns"]),
                "read outside observer",
            )
    gaps = [
        b["request_in_ns"] - a["request_end_ns"] for a, b in itertools.pairwise(drains)
    ]
    need(
        all(0 < x < MIN_IDLE_NS for x in gaps[:2]) and gaps[2] > MIN_IDLE_NS,
        "wrong request gaps",
    )
    return gaps


def check_worker(g, i, source):
    """Bind the child's own command log to the pipe, each response, and its next HOLD."""
    k = str(i)
    child, wire, full, err = source
    w = g["workers"][k]
    identity = [i, w["pid"], w["generation"]]
    need(
        child["identity"] == identity
        and _ns(child["identity"][0])
        and _ns(child["identity"][1]),
        "wrong child",
    )
    need(
        _ns(w["exit"])
        and w["exit"] == 0
        and w["reaped"] is True
        and w["forced"] is False
        and _ns(child["exit_duty"])
        and child["exit_duty"] == 0
        and not err,
        "unclean exit",
    )
    eof = child["eof_ns"]
    end = g["lengths"][k]
    need(
        ordered(g["pipe_shutdown_ns"], eof, w["wait_ns"])
        and _ns(end)
        and full[end:] == f"NPIPE1 CLOSED {eof}\n".encode(),
        "unexpected closure",
    )
    need(w["sha256"] == sha256(full).hexdigest(), "changed output")
    raw = full[:end]
    frames = g["frames"]
    commands = wire.splitlines(keepends=True)
    need(
        len(commands)
        == len(child["inputs"])
        == child["last_sequence"]
        == len(frames) + 1,
        "incomplete command tape",
    )
    # This fixture emits one sample per input and at most one completion per
    # positive command. Match in sequence, so warmup cannot be counted twice.
    outputs = iter(raw.splitlines(keepends=True))
    completed = iter(child["completions"])
    # Only the fourth fixture starts the 225 ms preparation. Require the
    # requested cancellation scenario instead of inferring it from a gap.
    need(len(child["cancelled"]) == (1 if i == 3 else 0), "wrong cancellation count")
    cancel = child["cancelled"][0] if i == 3 else None
    prior = [0, 0, 0, 0]
    last = g["begin_ns"]
    for s, (cmd, entry) in enumerate(zip(commands, child["inputs"], strict=True), 1):
        _, received, _ = entry
        frame = frames[s - 2] if s > 1 else None
        duty = frame["duty"][i] if frame else 0
        start = frame["writes"][k][0] if frame else g["begin_ns"]
        fields = cmd.split()
        need(
            len(fields) == 5
            and fields[1].isdigit()
            and cmd == f"NIF1 {int(fields[1])} {s} {duty} {int(s == 1)}\n".encode()
            and entry == [s, received, duty]
            and ordered(max(last, start), received, g["through_ns"]),
            "wrong command or receipt",
        )
        if not duty:
            line = next(outputs, b"")
            need(
                line.startswith(b"NDRAIN2 ") and len(line.split()) == 9,
                "missing HOLD snapshot",
            )
            ack = int(line.split()[6])
            work = " ".join(map(str, prior[:3]))
            need(
                line
                == f"NDRAIN2 {s} {received} {work} {ack} {prior[3]} {identity[2]}\n".encode()
                and received <= ack,
                "wrong HOLD snapshot",
            )
            last = ack
        elif frame["epoch"] == 3 and i == 3:
            need(isinstance(cancel, dict), "missing cancellation")
            # The next command must actually revoke this pending preparation.
            request = g["drains"][3]
            hold = request["sequences"][k]
            seen = child["inputs"][hold - 1][1]
            need(
                cancel["seq"] == s
                and cancel["hold_seq"] == hold == s + 1
                and cancel["start_ns"] == received
                and cancel["due_ns"] == received + 225_000_000
                and ordered(
                    received, request["request_in_ns"], seen, cancel["cancel_ns"]
                )
                and cancel["cancel_ns"] < cancel["due_ns"],
                "wrong cancellation",
            )
            last = received
        else:
            completion = next(completed, None)
            need(
                completion is not None and completion[0] == s,
                "wrong completion sequence",
            )
            _, admit, submit, finish, tiles = completion
            need(
                ordered(received, admit, submit, finish) and tiles == prior[3] + GRID,
                "wrong completion timing or tiles",
            )
            need(
                next(outputs, None)
                == f"NRESUME1 {s} {finish} {admit} {prior[2]}\n".encode(),
                "wrong resume",
            )
            prior = [admit, submit, finish, tiles]
            last = finish
        sample = next(outputs, b"").split()
        need(
            len(sample) == 4
            and sample[0] == b"NPROG1"
            and sample[1].isdigit()
            and sample[2:] == [str(prior[3]).encode(), str(duty).encode()]
            and ordered(last, int(sample[1]), g["through_ns"]),
            "wrong progress",
        )
        last = int(sample[1])
    need(
        not list(outputs) and not list(completed) and child["tiles"] == prior[3],
        "unmatched records",
    )
    local = {
        "identity": identity,
        "sha256": sha256(raw).hexdigest(),
        "through_ns": g["through_ns"],
        "frames": [
            dict(
                f,
                duty=[f["duty"][i]],
                writes={k: f["writes"][k]},
                sequences={k: f["sequences"][k]},
            )
            for f in frames
        ],
        "drains": [
            dict(d, reads={k: d["reads"][k]}, sequences={k: d["sequences"][k]})
            for d in g["drains"]
        ],
    }
    report = diagnose(local, raw, child["identity"])
    rows = report["windows"]
    need(
        [r["state"] for r in rows]
        == [
            "no_grant",
            "no_grant",
            "grant_no_completion" if cancel else "returned",
            "open",
        ],
        "inconsistent return",
    )
    if cancel:
        need(cancel["cancel_ns"] <= rows[3]["ack_ns"], "cancellation after ACK")
    return report


def analyze(group, sources):
    gaps = check_group(group)
    reports = [check_worker(group, i, sources[str(i)]) for i in SLOTS]
    requests = []
    for j, d in enumerate(group["drains"]):
        row = {"epoch": d["epoch"], "seq": d["sequences"]["0"]}
        for name in ("ack", "read"):
            times = [
                r["windows"][j][name + "_ns"] - d["request_in_ns"] for r in reports
            ]
            row[name] = {
                "by_slot_ns": times,
                "first_slot": times.index(min(times)),
                "last_slot": times.index(max(times)),
                "span_ns": max(times) - min(times),
            }
        requests.append(row)
    returns = [r["windows"][2] for r in reports]
    cancelled = {
        k: src[0]["cancelled"][0] for k, src in sources.items() if src[0]["cancelled"]
    }
    summary = {
        "gaps_ns": gaps,
        "requests": requests,
        "grant_from_end_ns": returns[0]["grant_from_end_ns"],
        "done_from_end_ns": [r["done_from_end_ns"] for r in returns],
        "delta_tiles": [
            r["windows"][3]["ack_tiles"] - r["windows"][2]["ack_tiles"] for r in reports
        ],
        "cancel_after_receipt_ns": {
            k: c["cancel_ns"] - c["start_ns"] for k, c in cancelled.items()
        },
        "max_sample_gaps_ns": [
            max(r["holds"][j]["max_gap_ns"] for r in reports) for j in (0, 1)
        ],
        "through_to_shutdown_ns": group["pipe_shutdown_ns"] - group["through_ns"],
    }
    return summary, reports


if __name__ == "__main__":
    print(json.dumps(analyze(*load(Path(sys.argv[1])))[0], indent=2))
