"""Leased single-GPU revocation under frequent local v3 hits. No model or pool.

Capture and replay are separate. A receipt timestamp does not identify which
callback was running at request entry. Never use these counts as an SRB pair.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bench_worker_drain as drain
    import verify_fleet_window as verify
    import verify_panel_receipts as panel
    from fleet_drain import _record_bytes
    from fleet_hit_timing import SLOW_ACK_NS, STAGES, hit_intervals, parse_hits
    from bench_pearl_peer import Peer, MAX_PROOFS
else:
    from . import bench_worker_drain as drain, verify_fleet_window as verify
    from .bench_pearl_peer import Peer, MAX_PROOFS
    from . import verify_panel_receipts as panel
    from .fleet_drain import _record_bytes
    from .fleet_hit_timing import SLOW_ACK_NS, STAGES, hit_intervals, parse_hits


def _idle():
    return SimpleNamespace(running=0, waiting=0, ttft_ms=None, itl_ms=None,
                           prefill=False, decoding=False, kv_fraction=.3)


def _counts(log):
    drain.require(log.strip())
    counts = [int(x) for x in re.findall(rb"\d+", log.strip().splitlines()[-1])]
    drain.require(len(counts) == 9 and counts[0] == 1 and counts[1] > 0
                  and counts[2] == counts[1] * 61440 and 0 < counts[3] <= counts[1]
                  and counts[3] == counts[4] == counts[5] and not any(counts[6:]))
    return counts


def _drains(output, frames, requests, counts, generation):
    events, snapshots = _record_bytes(output, frames, generation=generation)
    stats = drain.summary_from_events(events, frames, requests)
    if generation is not None:
        # This compact run has no cancelled attempts. Every measured HOLD
        # follows work and is followed by a completed resume before shutdown.
        drain.require(all(n % 61440 == 0 and n <= counts[2] for n in snapshots.values()))
        held = [snapshots[seq] for _, seq, _ in requests]
        drain.require(all(a < b for a, b in zip([0] + held, held + [counts[2]])))
        stats["ack_tiles"] = held
    return stats, events


def _hit_summary(rows, stages):
    """Raw-ns counts for every request and for ACK-entry strictly over 5 ms.

    ACK is the NDRAIN1 or NDRAIN2 ack field, matching bench_worker_drain.summary.
    ``matched`` means exact equality between drain done and NHIT1 done.
    ``done_before_entry`` covers all requests and is not a disjoint category.
    Coverage uses only matched rows and clips every stage to
    [max(done, entry), seen); the remainder of that window is unattributed.
    """
    def group(selected):
        matched = [row for row in selected if row["matched"]]
        overlap = {stage: 0 for stage in stages}
        window = 0
        for row in matched:
            window += row["window_ns"]
            for stage, ns in row["overlap_ns"].items():
                overlap[stage] += ns
        return dict(requests=len(selected), matched=len(matched),
                    unmatched=len(selected) - len(matched),
                    done_before_entry=sum(row["done"] < row["entry"] for row in selected),
                    window_ns=window, overlap_ns=overlap,
                    uncovered_ns=window - sum(overlap.values()))

    return dict(threshold_ns=SLOW_ACK_NS, all=group(rows),
                ack_entry_gt_5ms=group([row for row in rows
                                        if row["ack"] - row["entry"] > SLOW_ACK_NS]))


def _hit_timing(output, data, events):
    """Only equal callback completion times link events. Overlap does not imply causation."""
    hits = parse_hits(output, data["counters"][3])
    rows = []
    matches = []
    for entry, seq, _ in data["requests"]:
        # A JSON float can round the ACK delta across the strict threshold.
        drain.require(type(entry) is int and 0 <= entry < 2**63)
        seen, _, _, done, ack = events[seq]
        row = dict(entry=entry, ack=ack, done=done, matched=done in hits)
        rows.append(row)
        if not row["matched"]:
            continue
        match = hit_intervals(hits[done], entry, seen)
        row.update(window_ns=match["window_ns"], overlap_ns=match["overlap_ns"])
        matches.append(dict(sequence=seq, **match))
    return dict(hits=len(hits), matches=matches, summary=_hit_summary(rows, STAGES))


def _with_timing(result, output, data, events):
    enabled = data.get("attempt_timing", False)
    if enabled is not False:
        result["timing_ok"] = False
        if enabled is True and result.get("drain_ok", True):
            try:
                result.update(hit_timing=_hit_timing(output, data, events), timing_ok=True)
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                pass  # Keep the independent proof and drain results.
    return result


def capture(exe, device, cycles, root, *, attempt_timing=False, drain_tiles=False, proof_worker=False):
    drain.require(type(attempt_timing) is bool and type(drain_tiles) is bool and type(proof_worker) is bool)
    drain.require(not proof_worker or (drain_tiles and not attempt_timing),
                  "proof worker requires drain tiles and no attempt timing")
    drain.require(type(device) is int and 0 <= device <= 31 and type(cycles) is int and 1 <= cycles <= 64)
    exe = exe.resolve(strict=True)
    root = root.resolve()
    generation = secrets.token_hex(16) if drain_tiles else None
    root.mkdir(mode=0o700)
    log = root / "output"
    writer = drain.PipeRecorder()
    gate = drain.RequestGate(writer, drain.Policy())
    requests = []
    cmd = [exe, "--config", "profile.json", "--progress", "--drain-events", "--inference-pipe",
           "--stop-file", "stop"]
    if attempt_timing:
        cmd.append("--attempt-timing")
    if drain_tiles:
        cmd.extend(["--drain-tiles", generation])
    if proof_worker:
        cmd.append("--proof-worker")
    env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(cycles + 27), RAYON_NUM_THREADS="2")
    data = dict(exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(), device=device, cycles=cycles,
                frames=writer.frames, failures=writer.failures, requests=requests, target=214,
                attempt_timing=attempt_timing)
    if drain_tiles:
        data["drain_generation"] = generation
    if proof_worker:
        data["proof_worker_requested"] = True

    def sample_for(duration):
        end = time.monotonic() + duration
        while time.monotonic() < end:
            drain.require(not gate.failed and proc.poll() is None and not peer.error)
            gate.observe(_idle, raise_on_error=True)
            time.sleep(.045)

    try:
        with Peer(root, device, panel_mode="compact") as peer, writer.owned(), log.open("xb") as out:
            data["receipts"] = peer.receipts
            with subprocess.Popen(cmd, cwd=root, env=env, stdin=writer.reader,
                                  stdout=out, stderr=subprocess.STDOUT) as proc:
                data["pid"] = proc.pid
                try:
                    writer.child_started()
                    until = time.monotonic() + 8
                    while b"NPROG1 " not in verify._read(log, 16 * verify.LIMIT):
                        drain.require(time.monotonic() < until and proc.poll() is None and not peer.error)
                        time.sleep(.04)
                    sample_for(5)
                    for i in range(cycles):
                        ticket, = gate.arrive()
                        seq = writer.sequence
                        time.sleep(.060)
                        drain.require(gate.observe(_idle).permille == 0)
                        time.sleep(.045)
                        end = time.perf_counter_ns()
                        gate.end(ticket)
                        requests.append((ticket.request_in_ns, seq, end))
                        sample_for(.57 + .009 * (i % 5))
                    (root / "stop").touch()
                    drain.require(proc.wait(timeout=6) == 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=4)
        output = verify._read(log, 16 * verify.LIMIT)
        data.update(peer_error=peer.error, counters=_counts(output))
    finally:
        (root / "commands.json").write_text(json.dumps(data), encoding="ascii")
    drain.require(not peer.error and not writer.failures and not gate.failed
                  and data["counters"][3] == len(peer.receipts))
    stats, events = _drains(output, writer.frames, requests, data["counters"], generation)
    result = dict(receipts=len(peer.receipts), proof_ok=None, **stats)
    if proof_worker:
        result["proof_worker_requested"] = True
    return _with_timing(result, output, data, events)


def replay(root, reference, *, seen=None):
    """Check all captured proofs including the shutdown tail. Replay drain independently."""
    reference = reference.resolve(strict=True)
    drain.require(hashlib.sha256(reference.read_bytes()).hexdigest() == panel.CHECKER_SHA256)
    data = json.loads(verify._read(root / "commands.json", 4 * verify.LIMIT))
    # Snapshot once. The proof checker may take time, and counters, drain
    # and hit timings must all describe the same worker output.
    output = verify._read(root / "output", 16 * verify.LIMIT)
    counts = _counts(output)
    receipts = data["receipts"]
    drain.require(data["target"] == 214 and data["peer_error"] is None and data["counters"] == counts
                  and 0 < len(receipts) == counts[3] <= MAX_PROOFS
                  and len(list(root.glob("proof-*.b64"))) == len(receipts))
    geometry = verify.FleetGeometry.select(panel_mode="compact")
    roots, proofs, keys = set(), set(), set()
    deadline = time.monotonic() + 240
    last = verified = 0
    with tempfile.TemporaryDirectory() as work:
        for i, (stamp, name) in enumerate(receipts, 1):
            drain.require(name == f"proof-{i}.b64" and type(stamp) is int and last <= stamp < 2**63)
            last = stamp
            raw, meta = geometry.decode_proof(verify._read(root / name, verify.LIMIT))
            if verify._verify(raw, reference, Path(work), deadline):
                verified += 1
                keys.add(panel._solution_key(verify.HEADER, panel._solution(raw, "compact")))
            roots.add(meta["root_a"])
            proofs.add(meta["proof_sha256"])
    duplicates = 0 if seen is None else len(keys.intersection(seen))
    if seen is not None:
        seen.update(keys)
    result = dict(proof_ok=verified == len(receipts) == len(roots) == len(proofs) == len(keys),
                  verified=verified, unique_verified_solutions=len(keys), duplicates_with_earlier=duplicates,
                  receipts=len(receipts), unique_roots=len(roots), attempts=counts[1],
                  drain_ok=False, reference_sha256=panel.CHECKER_SHA256, pool_acceptance_checked=False)
    events = {}
    try:
        generation = data.get("drain_generation")
        worker = data.get("proof_worker_requested", False)
        drain.require("drain_generation" not in data or type(generation) is str)
        drain.require(type(worker) is bool)
        if worker:
            drain.require(generation is not None and data.get("attempt_timing", False) is False)
            result["proof_worker_requested"] = True
        frames = {int(k): v for k, v in data["frames"].items()}
        requests = data["requests"]
        drain.require(data["failures"] == [] and type(data["cycles"]) is int
                      and len(requests) == data["cycles"] and 1 <= len(requests) <= 64
                      and [r[1] for r in requests] == sorted(set(r[1] for r in requests)))
        stats, events = _drains(output, frames, requests, counts, generation)
        result.update(stats, drain_ok=True)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        pass
    return _with_timing(result, output, data, events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, action="append",
                        help="capture directory, repeat for offline union verification")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--miner", type=Path)
    mode.add_argument("--reference", type=Path)
    parser.add_argument("--device", type=int)
    parser.add_argument("--cycles", type=int)
    parser.add_argument("--attempt-timing", action="store_true", help="capture per-hit host timings")
    parser.add_argument("--drain-tiles", action="store_true", help="capture NDRAIN2 with one generation")
    parser.add_argument("--proof-worker", action="store_true",
                        help="experimental proof worker, requires --drain-tiles and no --attempt-timing")
    args = parser.parse_args()
    if args.miner and args.proof_worker and (not args.drain_tiles or args.attempt_timing):
        parser.error("--proof-worker requires --drain-tiles and no --attempt-timing")
    if not args.miner and (args.drain_tiles or args.proof_worker):
        parser.error("offline verification uses the captured generation")
    if args.miner:
        if args.device is None or args.cycles is None or len(args.root) != 1:
            parser.error("capture needs one new --root, a leased --device and --cycles")
        result = capture(args.miner, args.device, args.cycles, args.root[0],
                         attempt_timing=args.attempt_timing, drain_tiles=args.drain_tiles,
                         proof_worker=args.proof_worker)
        print(json.dumps(result))
        return 0 if result.get("timing_ok", True) else 1
    else:
        if args.device is not None or args.cycles is not None or args.attempt_timing:
            parser.error("offline verification takes only --root and --reference")
        union = set()
        reports = [replay(root, args.reference, seen=union) for root in args.root]
        ok = all(r["proof_ok"] and r["drain_ok"] and not r["duplicates_with_earlier"]
                 and r.get("timing_ok", True) for r in reports)
        print(json.dumps(dict(runs=reports, unique_verified_solutions=len(union), passed=ok)))
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
