"""Offline PTXAS1 preflight reconstruction. Only aggregate values leave the archive."""
import argparse
import base64
import hashlib
import json
from pathlib import Path


ARCHIVE = "bce70c65dcf7c0e6f3116f5d9af32ebf13c07fa5c112142e3acd2d94aef0e1d0"
SNAPSHOT = "09cf513c979b89377628a156e5207c0626e380c5c0e30264bc42a55c795bb10c"
DELIVERY = "c103a4176b340150eb203d466446f69af0b0cf2aef39c8c262c41320bb20fcbd"
SKIP = "1b1f5a6c67a2ad0291433abc5e512fe38cb90efe8fd4eddb45b921f204b4f921"


def require(ok, label):
    if not ok:
        raise ValueError(f"unexpected PTXAS1 evidence: {label}")


def checked(path, expected):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, "file digest")
    return json.loads(raw)


def unpack(entry):
    raw = base64.b64decode(entry["data"], validate=True)
    require(hashlib.sha256(raw).hexdigest() == entry["sha"], "stream digest")
    return list(map(json.loads, raw.splitlines()))


def summarize(archive):
    tags, files = archive["tags"], archive["files"]
    require(set(tags) == {"enter", "plan", "armed", "post"} and tags["enter"]["op"] == "arm",
            "expected passive observation only")
    require(tags["enter"]["inv"] == tags["armed"]["inv"] == tags["post"]["inv"], "run")
    require(set(files) == {".nv", ".freq", ".ctx"}, "unexpected experiment output")
    board, freq, contexts = (unpack(files[k]) for k in (".nv", ".freq", ".ctx"))
    failure = board.pop()
    cause, error, trace = failure["abort"]
    require((cause, error) == ("board", "RuntimeError") and
            [name for name, line in trace] == ["sample", "safe", "need"], "abort")
    abort = failure["t"][1]
    enter, plan, armed, post = (tags[k]["t"][1] for k in ("enter", "plan", "armed", "post"))
    require(enter < plan < armed < abort < post < archive["stock"]["t"][1], "phase order")
    require(len(board) == len(freq) == 214 and len(contexts) == 205, "sample counts")
    for series in (board, freq, contexts):
        last = enter
        for start, end, *_ in series:
            require(last <= start <= end < abort, "sample order")
            last = end
    for _, _, cards in contexts:
        require(len(cards) == 4 and all(c and c[0] == archive["pid"] for c in cards),
                "stock miner identity")
    temperatures = []
    for i, (_, _, _, cards) in enumerate(board):
        require(len(cards) == 4 and all(c[0] >= 512 and c[4] == 0 for c in cards),
                "free memory or monitored flags")
        temperatures.append([c[1] for c in cards])
        require([j for j, c in enumerate(cards) if c[1] >= 92] ==
                ([1] if i == len(board) - 1 else []), "admission threshold")
    stock, logs, state = (archive[k] for k in ("stock", "logs", "state"))
    require(stock["stock"] and stock["ctrl"] == "ready" and stock["miner"] == "running"
            and stock["ranks"] == 4 and stock["cap"] == 256 and stock["oom"] == 0
            and stock["profiles"] == 7 and stock["files"] == 52, "service configuration")
    require(logs["ok"] and not logs["oom"] and not logs["fail"] and logs["kv"] == [3719907],
            "service health")
    require(state["unit"] == "inactive" and state["engine"] == "ready"
            and state["miner"] == "running" and not state["hold"] and not state["paused"]
            and state["activity"] == [0, 0, 0], "final status")
    return dict(scope="passive_only", cuda_runs=0, measured_pairs=0, o1_speedup_pct=None,
                board_samples=len(board), clock_samples=len(freq), context_samples=len(contexts),
                min_c=list(map(min, zip(*temperatures))), max_c=list(map(max, zip(*temperatures))),
                last_c=temperatures[-1], last_free_mib=[c[0] for c in board[-1][3]],
                last_context_to_abort_ms=(abort - contexts[-1][1]) / 1e6,
                last_board_read_end_to_abort_ms=(abort - board[-1][1]) / 1e6,
                abort_to_post_ms=(post - abort) / 1e6, service_ready=True)


def followup(directory, archive):
    snapshot = checked(directory / "post-snapshot.json", SNAPSHOT)["result"]["vm"]
    require(snapshot["t"][1] > archive["t"][1] and snapshot["same_pid"]
            and snapshot["engine"] == "ready" and snapshot["miner"] == "running"
            and snapshot["unit"] == "inactive" and not snapshot["hold"]
            and not snapshot["paused"], "follow-up")
    delivery = checked(directory / "delivery-postfactum.json", DELIVERY)
    skip = checked(directory / "skip.json", SKIP)
    require(delivery["exact"] and delivery["skip"] == skip["at"]
            and skip["reason"] == "AssertionError" and delivery["queued"] < skip["at"],
            "local delivery")
    # These are host timestamps. Do not mix them with the board clock.
    return dict(followup_c=[c[1] for c in snapshot["cards"]], same_stock_process=True,
                queue_to_skip_ms=round((skip["at"] - delivery["queued"]) * 1000, 3),
                exact_delivery_confirmed_later=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--followup", type=Path, help="directory with the three private corroborating records")
    args = parser.parse_args()
    evidence = checked(args.archive, ARCHIVE)
    report = summarize(evidence)
    if args.followup:
        report.update(followup(args.followup, evidence))
    print(json.dumps(report, indent=2))
