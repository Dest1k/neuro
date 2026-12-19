#!/usr/bin/env python3
"""Four leased Linux GPUs, one synthetic 127.0.0.1 job per worker, no model.

Run under the site's bounded supervisor and independent demand/lease guard.
Revoke with SIGTERM or create ROOT/stop. The simulated idle signal below
does not monitor real demand. Record NVML, process identities and card
mapping separately over phases[].first_ns..last_ns (host monotonic ns).
Only warm holds count towards synthetic drain latency. Verify any receipts
offline with verify_fleet_window.py for proofs only. No inference SLO.
"""
import argparse
from contextlib import ExitStack
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

if __package__:
    from .bench_fleet_window import Peer, FleetGeometry, _reap_workers, require
    from .bench_pearl_peer import STOCK_JOB
    from .fleet_hit_timing import hit_intervals, parse_hits
    from .fleet_drain import _commands, _read_output, _record_bytes
    from .fleet_qualification import _distribution
    from .inference_control import Decision, InferencePipe, Policy, RequestGate
    from .verify_fleet_window import _progress, _totals_match
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_fleet_window import Peer, FleetGeometry, _reap_workers, require
    from bench_pearl_peer import STOCK_JOB
    from fleet_hit_timing import hit_intervals, parse_hits
    from fleet_drain import _commands, _read_output, _record_bytes
    from fleet_qualification import _distribution
    from inference_control import Decision, InferencePipe, Policy, RequestGate
    from verify_fleet_window import _progress, _totals_match


_NIF1_TTL_NS = 350_000_000


def _idle():
    return SimpleNamespace(running=0, waiting=0, ttft_ms=None, itl_ms=None,
                           prefill=False, decoding=False, kv_fraction=None)


def _check_hold_ack(frame, key, seen, ack):
    writes = frame.get("writes")
    bounds = writes.get(key) if isinstance(writes, dict) else None
    require(isinstance(bounds, (list, tuple)) and len(bounds) == 2
            and all(type(t) is int for t in bounds), "missing HOLD write bounds")
    before, after = bounds
    require(frame["start_ns"] <= before <= after <= frame["end_ns"]
            and before <= seen <= ack, "wrong HOLD write interval")
    # The command existed by both the end of this worker's write and its
    # observation. The writer may have been descheduled before recording
    # 'after'. Only reject a provably expired stamp, not a slow group send.
    require(ack - min(after, seen) < _NIF1_TTL_NS, "expired drain ACK")


def _audit(root, report, *, through_ns=None):
    """Check all closed phases before granting again, then replay through exit."""
    frames, phases = report["frames"], report["phases"]
    geometry = FleetGeometry.from_manifest(report)
    generations = report.get("drain_generations", {})
    observe = report.get("observe_drain", False)
    require(type(observe) is bool and (not observe or generations), "invalid observation mode")
    if observe:
        if __package__:
            from .drain_observation import checked_read
        else:
            from drain_observation import checked_read
    if "drain_generations" in report:
        require(type(generations) is dict and set(generations) == {str(d) for d in report["devices"]}
                and all(type(g) is str for g in generations.values())
                and len(set(generations.values())) == len(generations), "invalid drain generations")
    if "pipe_shutdown_ns" in report:
        shutdown = report["pipe_shutdown_ns"]
        require(frames and phases and phases[-1]["name"] in ("warm_hold", "final")
                and type(shutdown) is int and type(phases[-1]["last_ns"]) is int
                and frames[-1]["end_ns"] <= phases[-1]["last_ns"] <= shutdown < 2**63,
                "invalid final hold order")
    for i, device in enumerate(report["devices"]):
        key = str(device)
        path = root / key / "output"
        commands = _commands(frames, i, key)
        output = _read_output(path)
        events, snapshots = _record_bytes(output, commands, shutdown_ns=report.get("pipe_shutdown_ns"),
                                          generation=generations.get(key))
        for frame in frames:
            seq = frame["sequences"][key]
            if not commands[seq][2] and seq in events:
                # Check observed renewals too. A missing phase-opening ACK
                # is still handled by the exact sequence check below.
                _check_hold_ack(frame, key, events[seq][0], events[seq][-1])
        samples = _progress(output, {})
        first_grant = next((start for start, _, duty in commands.values() if duty), None)
        startup = [(t, n, duty) for t, n, duty in samples if first_grant is None or t < first_grant]
        require(startup and all(t > 0 and n == 0 and duty in (-1, 0) for t, n, duty in startup),
                "unexpected progress before first grant")
        require(all(t % geometry.tiles_per_attempt == 0 for _, t, _ in samples), "partial tile grid")
        previous_done = previous_tiles = 0
        for j, phase in enumerate(phases):
            first = phase["frame"]
            stop = phases[j + 1]["frame"] if j + 1 < len(phases) else len(frames)
            start, end = frames[first]["start_ns"], phase["last_ns"]
            # Include idle-check zeros between the end of a synthetic request
            # and the very first positive publication, even on a slow return.
            until = frames[stop]["start_ns"] if stop < len(frames) else (through_ns or end)
            active = phase["name"] in ("warmup", "resume")
            sequences = [f["sequences"][key] for f in frames[first:stop]]
            require(all(commands[s][2] == (1000 if active else 0) for s in sequences),
                    "unexpected permit during phase")
            if active:
                resumes = [s for s in sequences if s in events]
                require(len(resumes) == 1, "expected exactly one resume")
                seq = resumes[0]
                done, admit, prior = events[seq]
                require(prior == previous_done and start <= admit <= done, "resume did not follow hold")
                edge = done
                row = dict(sequence=seq, first_admitted_ns=admit, first_done_ns=done,
                           previous_done_ns=prior)
            else:
                seq = sequences[0]
                require(seq in events, "missing exact drain ACK")
                seen, admit, submit, done, edge = events[seq]
                require((phase["name"] == "cold") == (done == 0), "wrong cold/warm state")
                previous_done = done
                row = dict(sequence=seq, seen_ns=seen, admitted_ns=admit, submit_ns=submit,
                           done_ns=done, ack_ns=edge)
                if observe and "request_in_ns" in phase:
                    reads = phase.get("reads")
                    require(isinstance(reads, dict) and reads.keys() == generations.keys(),
                            "incomplete drain observations")
                    received = checked_read(output, reads[key], seq, max(edge, frames[first]["end_ns"]), end)
                    row.update(read_ns=received, stamp_to_read_ns=received - edge)
            rows = [(t, n, duty) for t, n, duty in samples if edge <= t < until]
            stamps = [edge, *(t for t, _, _ in rows), until]
            longest = max(b - a for a, b in zip(stamps, stamps[1:]))
            require(start <= edge < end <= until and len(rows) >= 2 and longest <= 200_000_000,
                    f"insufficient progress coverage device={key} phase={phase['name']} "
                    f"rows={len(rows)} max_gap_ns={longest}")
            require(all(duty == (1000 if active else 0) for _, _, duty in rows), "lost permit")
            if active:
                require(rows[-1][1] > rows[0][1] >= previous_tiles, "no active progress")
            else:
                require(rows[0][1] == rows[-1][1] and (done or not rows[0][1]), "work during HOLD")
                if generations:
                    require(snapshots[seq] == rows[0][1], "work between ACK and first held sample")
                    row["ack_tiles"] = snapshots[seq]
            previous_tiles = rows[-1][1]
            phase["workers"][key] = dict(row, first_tiles=rows[0][1], last_tiles=previous_tiles)
        if "pipe_shutdown_ns" in report:
            # Keep both required samples inside the phase. Continue the same
            # coverage rule to shutdown, then check only observed rows.
            last_stamp = rows[-1][0]
            for t, n, duty in samples:
                if t < end:
                    continue
                require(n == previous_tiles and (duty == 0 or (t >= shutdown and duty == -1)),
                        "unexpected progress after final hold")
                if t < shutdown:
                    require(t - last_stamp <= 200_000_000, "final hold coverage gap")
                    last_stamp = t
            require(shutdown - last_stamp <= 200_000_000, "final hold coverage gap")
            require(report["workers"][key]["counters"][2] == previous_tiles, "work after final ACK")

    for phase in phases:
        workers = phase["workers"]
        field = "first_done_ns" if phase["name"] in ("warmup", "resume") else "ack_ns"
        slow = max(workers, key=lambda d: workers[d][field])
        phase.update(first_ns=workers[slow][field], last_device=int(slow))
        if "request_in_ns" in phase:
            require(phase["request_in_ns"] <= frames[phase["frame"]]["start_ns"], "wrong arrival")
            phase["drain_ns"] = phase["first_ns"] - phase["request_in_ns"]
            if observe:
                reader = max(workers, key=lambda d: workers[d]["read_ns"])
                phase["last_read_device"] = int(reader)
                phase["arrival_to_read_ns"] = workers[reader]["read_ns"] - phase["request_in_ns"]


def _attribute(report, hits):
    """Match only the same PID and exact callback completion. Keep unmatched gaps."""
    for phase in report["phases"]:
        if "request_in_ns" not in phase:
            continue
        entry = phase["request_in_ns"]
        frame = report["frames"][phase["frame"]]
        for key, worker in phase["workers"].items():
            done, seen = worker["done_ns"], worker["seen_ns"]
            before, after = frame["writes"][key]
            require(entry <= frame["start_ns"] <= before <= after <= frame["end_ns"]
                    and before <= seen <= worker["ack_ns"], "wrong command interval")
            times = hits[key].get(done)
            worker.update(return_after_entry_ns=max(0, done - entry),
                          host_wait_ns=seen - max(entry, done),
                          observe_lower_bound_ns=max(0, seen - after),
                          ack_after_seen_ns=worker["ack_ns"] - seen,
                          hit=hit_intervals(times, entry, seen) if times else None)


def run(root, miner, devices, *, cycles=None, panel="square", available=None,
        attempt_timing=False, zero_seconds=None, stock_difficulty=False, drain_tiles=False,
        observe_drain=False, proof_worker=False):
    """available() may raise to revoke the trial. A revoked trial cannot resume."""
    require(sys.platform == "linux" and os.geteuid() != 0, "use non-root Linux")
    require(len(devices) == 4 and len(set(devices)) == 4
            and all(type(d) is int and 0 <= d <= 31 for d in devices), "four distinct GPUs required")
    require(panel in ("square", "compact"), "invalid plan")
    require(type(stock_difficulty) is bool, "invalid difficulty mode")
    require(type(drain_tiles) is bool, "invalid drain mode")
    require(type(observe_drain) is bool and (not observe_drain or drain_tiles),
            "drain observation requires tile snapshots")
    require(type(proof_worker) is bool, "invalid proof worker mode")
    require(not proof_worker or (drain_tiles and attempt_timing is False),
            "proof worker requires drain tiles and no attempt timing")
    if zero_seconds is None:
        cycles = 3 if cycles is None else cycles
        require(type(cycles) is int and 3 <= cycles <= 8, "invalid plan")
    else:
        require(type(zero_seconds) is int and 1 <= zero_seconds <= 30
                and cycles is None and not attempt_timing and not stock_difficulty, "invalid zero plan")
        cycles = 0
    root, miner = Path(root).resolve(), Path(miner).resolve(strict=True)
    geometry = FleetGeometry.select(panel_mode=panel)
    report = dict(devices=list(devices), **asdict(geometry), cycles=cycles, workers={}, frames=[], phases=[],
                  exe_sha256=hashlib.sha256(miner.read_bytes()).hexdigest(), synthetic_arrivals=True,
                  pool_acceptance_checked=False, calls=[], decode=False, drain_events=True,
                  pipe=True, attempt_timing=attempt_timing, finished=False, proof_ok=None)
    if stock_difficulty:
        report["stock_job"] = STOCK_JOB.copy()
    if proof_worker:
        report["proof_worker_requested"] = True
    if drain_tiles:
        # Public observation IDs, independent of OS PID reuse.
        report["drain_generations"] = {str(d): secrets.token_hex(16) for d in devices}
    observer = None
    if observe_drain:
        report["observe_drain"] = True
    root.mkdir(mode=0o700)
    workers, peers, writers = {}, {}, {}
    clock = time.perf_counter_ns
    deadline = clock() + 40_000_000_000
    stop = root / "stop"
    marker = root / "zero.json"
    frozen = False

    def authorized():
        if available:
            available()
        require(clock() < deadline, "trial expired")

    def check():
        authorized()
        require(not stop.exists(), "trial stopped")
        require(all(p.poll() is None and not peers[d].error for d, p in workers.items()),
                "worker or peer failed")

    def publish(action, epoch, _sample):
        require(not frozen or not action.permille, "grant after permanent hold")
        begin = clock()
        if action.permille and not any(report["frames"][-1]["duty"]):
            # Cover the zero heartbeats issued during the idle check too.
            # A failed audit closes all four pipes before the next grant.
            _audit(root, report, through_ns=begin)

        def recheck_grant():
            check()
            now = clock()
            require(now - begin < 200_000_000 and now - report["frames"][-1]["start_ns"] < _NIF1_TTL_NS,
                    "stale decision or expired heartbeat")

        start = clock()
        seq, writes = {}, {}
        for d, w in writers.items():
            if action.permille:
                recheck_grant()
            before = clock()
            seq[str(d)] = w.send(action)
            writes[str(d)] = [before, clock()]
        if action.permille:
            recheck_grant()
        report["frames"].append(dict(start_ns=start, end_ns=clock(), reason=action.reason,
                                     sequences=seq, writes=writes, duty=[action.permille] * 4, epoch=epoch))

    gate = RequestGate(publish, Policy(), clock=clock)

    def phase(name, seconds):
        check()
        item = dict(name=name, workers={}, frame=len(report["frames"]))
        active = name in ("warmup", "resume")
        if name in ("warm_hold", "hold"):
            if observer:
                observer.arm()
                item["reads"] = {}
            ticket, = gate.arrive()
            require(not gate.failed, "failed to revoke all grants")
            item.update(request_in_ns=ticket.request_in_ns, epoch=ticket.epoch)
        elif active:
            while True:
                check()
                decision = gate.observe(_idle, raise_on_error=True)
                require(not gate.failed, "permit channel failed")
                if decision.permille == 1000:
                    item["frame"] = len(report["frames"]) - 1
                    break
                time.sleep(.05)
        else:
            publish(Decision(0, False, name), None, None)
        report["phases"].append(item)
        until = clock() + int(seconds * 1e9)
        while True:
            if "reads" in item:
                observer.wait(.05, report["frames"][item["frame"]]["sequences"], item["reads"])
            else:
                time.sleep(.05)
            check()
            if clock() >= until:
                break
            if active:
                decision = gate.observe(_idle, raise_on_error=True)
                require(not gate.failed and decision.permille == 1000, "lost idle grant")
            else:
                publish(Decision(0, False, name), item.get("epoch"), None)
        item["last_ns"] = clock()
        if not active:
            _audit(root, report)
            if "epoch" in item:
                gate.end(ticket)
                item["request_end_ns"] = clock()

    try:
        with ExitStack() as stack, ExitStack() as channels:
            try:
                for d in devices:
                    check()
                    work = root / str(d)
                    peer = peers[d] = stack.enter_context(Peer(
                        work, d, panel_mode=panel, stock_difficulty=stock_difficulty))
                    writer = writers[d] = channels.enter_context(InferencePipe().owned())
                    out = stack.enter_context((work / "output").open("xb"))
                    cmd = [miner, "--config", peer.profile, "--progress", "--drain-events",
                           "--inference-pipe", "--stop-file", stop]
                    if drain_tiles:
                        cmd.extend(["--drain-tiles", report["drain_generations"][str(d)]])
                    if attempt_timing:
                        cmd.append("--attempt-timing")
                    if proof_worker:
                        cmd.append("--proof-worker")
                    workers[d] = subprocess.Popen(
                        cmd, cwd=work, stdin=writer.reader, stdout=out, stderr=subprocess.STDOUT,
                        env=dict(os.environ, RAYON_NUM_THREADS="2", NEURO_MAX_SECONDS="45",
                                 NEURO_MAX_ATTEMPTS=""))
                    writer.child_started()
                    report["workers"][str(d)] = dict(pid=workers[d].pid)
                # The independent observer can bind process generations while
                # the workers are still alive. This file is not proof of identity.
                (root / "workers.json").write_text(json.dumps(report["workers"]), encoding="ascii")
                startup = clock() + 8_000_000_000
                while not all(b"NPROG1 " in (root / str(d) / "output").read_bytes() for d in devices):
                    check()
                    require(clock() < startup, "startup timeout")
                    time.sleep(.05)
                if observe_drain:
                    if __package__:
                        from .drain_observation import observe
                    else:
                        from drain_observation import observe
                    observer = stack.enter_context(observe({str(d): root / str(d) / "output" for d in devices}))
                phase("cold", 1.)
                phase("warmup", 2.)
                if zero_seconds is None:
                    for cycle in range(cycles):
                        phase("hold" if cycle else "warm_hold", .4 if cycle else 2.)
                        phase("resume", .7)
                    phase("final", .4)
                else:
                    # One-way transition. First replay all four exact ACKs
                    # and check zero duty, heartbeat coverage and flat tiles.
                    frozen = True
                    phase("warm_hold", 1.)
                    check()
                    hold = report["phases"][-1]
                    ready = clock()
                    end = ready + zero_seconds * 1_000_000_000
                    require(end < deadline, "insufficient time for zero interval")
                    report["zero"] = dict(ready_ns=ready, until_ns=end,
                                          ack_ns=hold["first_ns"], workers=hold["workers"].copy())
                    # The operator must independently supervise all PIDs,
                    # demand and remaining time. Keep a single continuous
                    # zero phase from the first ACK through pipe shutdown.
                    tmp = root / "zero.tmp"
                    tmp.write_text(json.dumps(report["zero"]), encoding="ascii")
                    check()
                    require(clock() < end, "zero window already expired")
                    tmp.replace(marker)
                    try:
                        while clock() < end:
                            check()
                            publish(Decision(0, False, "warm_hold"), hold["epoch"], None)
                            time.sleep(.05)
                        check()
                        hold["last_ns"] = clock()
                    finally:
                        marker.unlink(missing_ok=True)
            finally:
                error = sys.exc_info()[1]
                report["pipe_shutdown_ns"] = clock()
                try:
                    channels.close()
                finally:
                    try:
                        try:
                            stop.touch(exist_ok=False)
                        except FileExistsError:
                            require(error is not None, "external stop before shutdown")
                    finally:
                        _reap_workers(workers, report, error, [])
        for d in devices:
            worker = report["workers"][str(d)]
            output = (root / str(d) / "output").read_bytes()
            counts = list(map(int, re.findall(rb"\d+", output.strip().splitlines()[-1])))
            worker.update(error=peers[d].error, receipts=peers[d].receipts, counters=counts)
            require(worker["exit"] == 0 and not worker["error"] and len(counts) == 9
                    and _totals_match(output, counts) and counts[0] == 1 and counts[1] > 0
                    and counts[2] == counts[1] * geometry.tiles_per_attempt
                    and counts[3] == counts[4] == counts[5] == len(peers[d].receipts)
                    and not any(counts[6:]), "inconsistent worker result")
        _audit(root, report)
        if zero_seconds is not None:
            require(report["zero"]["workers"] == report["phases"][-1]["workers"],
                    "zero interval changed after handoff")
        if attempt_timing:
            _attribute(report, {key: parse_hits((root / key / "output").read_bytes(), worker["counters"][3])
                                for key, worker in report["workers"].items()})
        drains = [p for p in report["phases"] if "drain_ns" in p]
        if observe_drain:
            report["synthetic_arrival_to_read_ms"] = _distribution(
                [p["arrival_to_read_ns"] / 1e6 for p in drains])
        worst = max(drains, key=lambda p: p["drain_ns"])
        authorized()  # The shutdown above created our own stop file.
        report.update(finished=True, synthetic_drain_ms=_distribution([p["drain_ns"] / 1e6 for p in drains]),
                      worst_device=worst["last_device"], worst_epoch=worst["epoch"])
        return report
    finally:
        (root / "result.json").write_text(json.dumps(report), encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--devices", nargs=4, type=int, default=[0, 1, 2, 3])
    plan = parser.add_mutually_exclusive_group()
    plan.add_argument("--cycles", type=int, help="3 to 8 resume cycles (default 3)")
    plan.add_argument("--zero-seconds", type=int, help="warm once, hold for 1 to 30 seconds, never resume")
    parser.add_argument("--panel", choices=("square", "compact"), default="square")
    parser.add_argument("--attempt-timing", action="store_true", help="diagnostic NHIT1 and CUDA events")
    parser.add_argument("--drain-tiles", action="store_true", help="require NDRAIN2 tile snapshots at every ACK")
    parser.add_argument("--proof-worker", action="store_true",
                        help="experimental proof worker, requires --drain-tiles and no --attempt-timing")
    parser.add_argument("--observe-drain", action="store_true",
                        help="also timestamp complete HOLD reads during synthetic requests (requires --drain-tiles)")
    parser.add_argument("--stock-difficulty", action="store_true",
                        help="diagnostic 2**203 target, also pass --stock-difficulty to the verifier")
    args = parser.parse_args()
    if args.observe_drain and not args.drain_tiles:
        parser.error("--observe-drain requires --drain-tiles")
    if args.proof_worker and (not args.drain_tiles or args.attempt_timing):
        parser.error("--proof-worker requires --drain-tiles and no --attempt-timing")
    if args.stock_difficulty and args.zero_seconds is not None:
        parser.error("--stock-difficulty cannot be used with --zero-seconds")
    revoked = False

    def stop(*_):
        nonlocal revoked
        revoked = True

    def guard():
        require(not revoked, "trial revoked")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    data = run(args.root, args.miner, args.devices, cycles=args.cycles, panel=args.panel, available=guard,
               attempt_timing=args.attempt_timing, zero_seconds=args.zero_seconds,
               stock_difficulty=args.stock_difficulty, drain_tiles=args.drain_tiles,
               observe_drain=args.observe_drain, proof_worker=args.proof_worker)
    summary = {k: data[k] for k in ("finished", "synthetic_drain_ms", "worst_device", "worst_epoch")}
    if args.observe_drain:
        summary["synthetic_arrival_to_read_ms"] = data["synthetic_arrival_to_read_ms"]
    if args.proof_worker:
        summary["proof_worker_requested"] = data["proof_worker_requested"]
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
