# SPDX-License-Identifier: MIT
"""One idle TP4 calibration using the same supervised Fleet as the overlap run.

The caller supplies the pinned, isolated worker kit and the external stock
window. No model client, observer, pool, service manager or grant issuer here.
"""
from typing import NamedTuple
from time import monotonic_ns

from ..ackrange631 import analyze_revoke_pulse
from .latency import after_exit

MS = 1_000_000
SECOND = 1000 * MS
PULSE = 5 * MS
TILES = 61440


class Warm(NamedTuple):
    """Only the zero-duty receipt shape used by Fleet._freeze."""
    sequence: int
    sent_ns: int
    expires_ns: int
    duty: int
    release: bool
    ack: bytes


class Cold:
    Warm = Warm


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def result(raw, hw, fleet, until):
    """Keep adverse timing as data. Reject partial or unbound evidence."""
    rows = raw["ranks"]
    require(raw["released"] is hw["ok"] is True and raw["until_ns"] == until
            and type(until) is int and len(hw["workers"]) == 4
            and set(rows) == set("0123") and raw["writes"] == [], "incomplete cold exit")
    revoke = raw["revoke_ns"]
    require(until-PULSE <= revoke <= until, "unbound recall")
    metrics = analyze_revoke_pulse(revoke, rows)
    verdict = True
    for i, w in enumerate(hw["workers"]):
        r, writer = rows[str(i)], fleet.writers[i]
        t, cmds = r["timings"], r["commands"]
        seq = writer.grant
        require(r["pid"] == w["pid"] == writer.pid and r["generation"] == writer.gen
                and r["uuid"] == writer.gpu and writer.closing and writer.discharged
                and writer.resume == (t["done_ns"], t["admit_ns"])
                and r["tiles"] == TILES and w["observed"] >= 2
                and w["released"] is w["absent"] is True
                and r["reset_ns"] == w["reset_ns"] < w["confirmed_lo_ns"] <= r["release_ns"]
                and r["release_ns"] - r["reset_ns"] <= 300*MS, "unbound worker exit")
        require(type(seq) is int and seq >= 4 and set(cmds) == set(range(1, seq+2))
                and all(v[2] == int(k == seq) for k, v in cmds.items())
                and cmds[seq] == (t["grant_ns"], t["grant_end_ns"], 1)
                and cmds[seq+1] == (t["hold_ns"], t["hold_end_ns"], 0),
                "missing or repeated grant")
        require(raw["started_ns"] <= t["warm_ns"] <= t["warm_ack_ns"] <= t["ready_ns"]
                <= t["rearm_ns"] <= t["rearm_ack_ns"] <= t["prepared_ns"]
                <= until-PULSE <= t["grant_ns"] <= t["grant_end_ns"] <= revoke
                and t["grant_ns"] <= t["admit_ns"] <= t["submit_ns"] <= t["done_ns"]
                <= t["seen_ns"] <= t["ack_ns"], "wrong command order")
        m = metrics["cards"][str(i)]
        m["host_ns"] = after_exit(writer, t)
        m.update(ready_ns=t["ready_ns"]-raw["started_ns"],
                 rearm_to_prepared_ns=t["prepared_ns"]-t["rearm_ns"],
                 grant_to_admit_ns=t["admit_ns"]-t["grant_ns"],
                 submit_to_done_ns=t["done_ns"]-t["submit_ns"],
                 completion_margin_ns=until-t["done_ns"],
                 hold_margin_ns=until-t["hold_end_ns"],
                 ack_margin_ns=PULSE-(t["ack_ns"]-revoke),
                 release_margin_ns=300*MS-m["reset_to_release_ns"])
        ok = min(m[k] for k in ("completion_margin_ns", "hold_margin_ns", "ack_margin_ns")) >= 0
        require(r["within_limit"] is ok, "contradictory time verdict")
        verdict &= ok
    require(raw["ok"] is verdict, "contradictory fleet verdict")
    return dict(timing_pass=verdict, metrics=metrics, tiles_per_rank=TILES,
                elapsed_ns=raw["finished_ns"]-raw["started_ns"],
                min_free=hw["min_free"], peak=hw["peak"])


def pulse(kit, operation, gate, record):
    """One fresh worker root per durable operation. No permission before ready."""
    deadline = monotonic_ns() + 40*SECOND
    gate.require_reserve(deadline)
    with kit.safety.Safety(kit.devices, kit.inference, operation=operation,
                           deadline_ns=deadline, protect=gate.safe, board=kit.board) as safety:
        horizon = None

        def armed(op, until):
            return (op == operation and until == horizon and gate.covers(until)
                    and safety.armed(op, until) is True)

        def fresh():
            nonlocal horizon
            require(horizon is None, "already issued")
            horizon = monotonic_ns() + PULSE
            require(gate.covers(horizon), "stale admission")
            return horizon

        with kit.native.Fleet(kit.root, kit.devices, deadline_ns=deadline, seconds=40,
                              check=safety.check, armed=armed, release=safety.release,
                              retire=safety.retire, native_sha=kit.native_sha, publish=Cold) as fleet:
            gate.bind(fleet)
            try:
                safety.bind(fleet)
                # A crash from here on must be treated as potentially active,
                # even if no process ID or grant receipt ever reaches the owner.
                require(record("intent", operation, fleet.generations) is True,
                        "worker intent not durable")
                require(gate.safe(), "withdrawn before startup")
                fleet.prepare()
                require(safety.ready() is True, "worker not ready")
                gate.before_grant()
                fleet.cold(operation, fresh)
                raw = fleet.finish()
                hw = safety.finish()
                require(record("exit", raw, hw) is True, "exit record unconfirmed")
                return result(raw, hw, fleet, horizon)
            except BaseException as first:
                # A partially published command is already spent. No retry.
                try:
                    if fleet.state in ("warm", "frozen"):
                        fleet.revoke("aborted")
                    if fleet.thread is not None and fleet.result is None and fleet.state != "done":
                        fleet.finish()
                except BaseException as cleanup:
                    first.add_note("retirement: " + type(cleanup).__name__)
                try:
                    record("fault", fleet.diagnostic, fleet.result)
                except BaseException as fault:
                    first.add_note("diagnostic: " + type(fault).__name__)
                raise
            finally:
                gate.unbind()
