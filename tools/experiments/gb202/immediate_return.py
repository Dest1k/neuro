"""Check the observed stock restart when the journal has no deferred tag.

This offline check complements the trial, inventory and archive verifiers.
An ambiguous observation requires independent readback. Never authorize a
launch or repeat a completed operation on the basis of this check.
"""

import json


def check_immediate(snapshots):
    """Match every observation to one complete, confirmed return."""
    def need(ok, reason):
        if not ok:
            raise ValueError(reason)

    def tick(stamp):
        need(type(stamp[1]) is int and stamp[1] > 0, "monotonic timestamp")
        return stamp[1]

    def wire(value):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)

    second = 1_000_000_000
    order = ("enter", "mapping", "hold", "ready", "go", "granted", "complete",
             "post", "release", "reply", "restored")
    need(bool(snapshots), "missing observations")
    last = snapshots[-1]["result"]
    tags = last["tags"]
    need(set(tags) == set(order) | {"hold-intent"}, "unexpected or missing tag")
    at = {k: tick(v["t"]) for k, v in tags.items()}
    need(all(at[a] < at[b] for a, b in zip(order, order[1:])), "tag order")
    need(at["release"] - at["post"] < 35 * second and
         at["restored"] - at["reply"] < 72 * second and
         at["restored"] - at["post"] < 145 * second, "return deadline")
    inv = tags["enter"]["inv"]
    need(type(inv) is str and inv and all(tags[k]["inv"] == inv for k in order
                                         if k not in ("mapping", "reply")), "invocation")
    held, restored = tags["hold"], tags["restored"]
    need(wire(tags["hold-intent"]) == wire(held), "hold identity")
    need(tags["reply"]["confirmed"] is True and restored["deferred"] is False,
         "unconfirmed or deferred return")
    post = tags["post"]
    need((post["result"], post["exit_code"], post["exit_status"]) ==
         ("success", "exited", "0"), "unsuccessful exit")
    need(all(type(v) is int and v == 0 for v in
             (tags["complete"]["incoming"], tags["complete"]["unknown"])), "demand")
    old, new, runtime = held["gen"], restored["gen"], held["runtime"]
    need(all(type(v) is int and v >= 0 for v in (old, new, runtime)) and old < new,
         "return generation")
    need(all(type(v["pid"]) is int and v["pid"] > 0 for v in (held, restored))
         and held["pid"] != restored["pid"], "restart identity")

    seen, previous, generation = set(), 0, old
    observed_hold = False
    for index, record in enumerate(snapshots):
        start, end = tick(record["start"]), tick(record["end"])
        need(previous < start <= end, "observation order")
        previous = end
        row = record["result"]
        current = row["tags"]
        need(seen <= set(current) <= set(tags), "tag disappeared or unexpected")
        need(all(wire(v) == wire(tags[k]) and at[k] <= end for k, v in current.items())
             and all(k in current or stamp >= start for k, stamp in at.items()),
             "changed, premature or missing tag")
        seen = set(current)
        need(row["engine"] == "ready" and row["busy"] is False and
             type(row["hold"]) is bool, "status")
        need(row["unit"] in ("active", "deactivating", "inactive") and
             (row["unit"] == "inactive") == (index == len(snapshots) - 1), "exit")
        gen, run = row["gen"]
        need(type(gen) is int and type(run) is int and run == runtime and
             gen in (old, new) and gen >= generation, "generation discontinuity")
        generation = gen
        if end < at["release"]:
            observed_hold = True
            need(row["hold"] and gen == old, "unexpected pre-release state")
        if start > at["reply"]:
            need(not row["hold"], "hold after release")
        if gen == old:
            need(row["miner"] == "stopped", "old generation still running")
        else:
            need(start > at["reply"] and not row["hold"] and
                 row["miner"] in ("starting", "running"), "unconfirmed restart")
    need(observed_hold and generation == new and last["miner"] == "running",
         "missing hold or return")
    return {"post_to_restored_ns": at["restored"] - at["post"],
            "reply_to_restored_ns": at["restored"] - at["reply"]}
