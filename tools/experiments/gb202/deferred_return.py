"""Offline check of the delayed stock restart observed after a clean GPU trial.

Only the return segment is checked here. The caller must independently verify
the original admission, stage results, archive bytes and GPU readbacks. Never
use this function to issue a grant or to classify an incomplete run as idle.
"""

import hashlib
import json

_SECOND = 1_000_000_000
_ORDER = ("enter", "mapping", "hold", "ready", "go", "granted", "complete",
          "post", "release", "reply", "deferred", "restored")


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _ns(stamp):
    ns = stamp[1]
    _need(type(ns) is int and ns > 0, "monotonic timestamp")
    return ns


def _wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode()


def check_deferred_return(snapshots):
    """Check one generation, a confirmed release and a bounded busy interval.

    Input is the original sequence of status envelopes in observation order.
    Preserve the final tags, including deferred, exactly as received. Require
    every earlier snapshot to agree with the final record and time bounds.
    """
    _need(bool(snapshots), "missing observations")
    last = snapshots[-1]["result"]
    tags = last["tags"]
    _need(set(tags) == set(_ORDER) | {"hold-intent"}, "incomplete or failed trial")
    at = {key: _ns(tag["t"]) for key, tag in tags.items()}
    _need(all(at[a] < at[b] for a, b in zip(_ORDER, _ORDER[1:])), "tag order")
    _need(_wire(tags["hold-intent"]) == _wire(tags["hold"]), "hold identity")
    inv = tags["enter"]["inv"]
    _need(type(inv) is str and inv and all(
        v["inv"] == inv for k, v in tags.items() if k not in ("mapping", "reply")
    ), "invocation")
    post = tags["post"]
    _need((post["result"], post["exit_code"], post["exit_status"]) ==
          ("success", "exited", "0"), "unsuccessful exit")
    demand = tags["complete"]
    _need(all(type(demand[k]) is int and demand[k] == 0 for k in ("incoming", "unknown")),
          "demand during trial")
    _need(tags["reply"]["confirmed"] is True, "release not confirmed")
    hold, deferred, restored = (tags[k] for k in ("hold", "deferred", "restored"))
    old, new, runtime = hold["gen"], restored["gen"], hold["runtime"]
    _need(all(type(n) is int and n >= 0 for n in (old, new, runtime, deferred["gen"]))
          and old < new == deferred["gen"], "return generation")
    _need(all(type(t["pid"]) is int and t["pid"] > 0 for t in (hold, restored))
          and restored["deferred"] is True and restored["pid"] != hold["pid"],
          "restart identity")
    _need(at["release"] - at["post"] < 35 * _SECOND and
          at["restored"] - at["reply"] < 72 * _SECOND and
          at["restored"] - at["post"] < 145 * _SECOND, "return deadline")
    _need(last["archive"]["deferred"] == hashlib.sha256(_wire(deferred)).hexdigest(),
          "deferred digest")

    busy_count = 0
    observed_hold = False
    previous_end = 0
    previous_tags = set()
    generation = old
    for i, record in enumerate(snapshots):
        start, end = _ns(record["start"]), _ns(record["end"])
        _need(previous_end < start <= end, "overlapping or reordered observations")
        previous_end = end
        row = record["result"]
        seen = row["tags"]
        _need(previous_tags <= set(seen) <= set(tags), "tag disappeared or unexpected")
        _need(all(_wire(v) == _wire(tags[k]) and at[k] <= end for k, v in seen.items())
              and all(k in seen or time >= start for k, time in at.items()),
              "changed, premature or missing tag")
        previous_tags = set(seen)
        _need(row["engine"] == "ready" and type(row["busy"]) is bool and
              type(row["hold"]) is bool, "status")
        _need(row["unit"] in ("active", "deactivating", "inactive"), "unit state")
        _need((row["unit"] == "inactive") == (i == len(snapshots) - 1), "exit")
        gen, run = row["gen"]
        _need(type(gen) is int and type(run) is int and run == runtime and
              gen in (old, new) and gen >= generation, "generation discontinuity")
        generation = gen
        if end < at["release"]:
            observed_hold = True
            _need(row["hold"] and gen == old and row["miner"] == "stopped",
                  "unexpected pre-release state")
        if start > at["reply"]:
            _need(not row["hold"], "hold after release")
        if gen == new:
            _need(start > at["reply"] and not row["hold"], "early restart")
            _need(row["miner"] in ("starting", "running"), "unexpected restart state")
        elif start > at["reply"]:
            _need(row["miner"] == "stopped", "old generation still running")
        if start > at["deferred"]:
            _need(gen == new, "different deferred generation")
        if row["busy"]:
            _need(at["deferred"] < start <= end < at["restored"] and
                  row["unit"] == "deactivating" and row["miner"] == "starting"
                  and not row["hold"] and gen == new, "busy outside delayed restart")
            busy_count += 1
    _need(observed_hold and busy_count > 0 and not last["busy"] and not last["hold"] and
          last["miner"] == "running" and generation == new, "unconfirmed return")
    return {"busy_snapshots": busy_count,
            "post_to_restored_ns": at["restored"] - at["post"],
            "reply_to_restored_ns": at["restored"] - at["reply"]}
