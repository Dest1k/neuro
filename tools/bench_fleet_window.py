"""Linux-only, bounded multi-GPU inference window. No credentials or service control.

The caller supplies one authorized request function and a site-specific guard.
Run only under an exclusive lease. Uses the real CUDA worker and loopback v3
shares for independent verification after the test.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import threading
import time

if __package__:
    from .bench_pearl_peer import Peer
    from .fleet_geometry import FleetGeometry
    from .fleet_drain import read_drains
    from .bench_vllm_residual import request_binding, summarize_overlap
    from .inference_control import Decision, InferencePipe, Policy, RequestGate, Writer
    from .vllm_signals import Collector, read_metrics
else:
    from bench_pearl_peer import Peer
    from fleet_geometry import FleetGeometry
    from fleet_drain import read_drains
    from bench_vllm_residual import request_binding, summarize_overlap
    from inference_control import Decision, InferencePipe, Policy, RequestGate, Writer
    from vllm_signals import Collector, read_metrics


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def _wait_process(proc, interrupts):
    """Retry one interrupted wait within its original three-second budget."""
    timeout = 3
    deadline = time.monotonic() + timeout
    for _ in range(2):
        try:
            proc.wait(timeout=timeout)
            return True
        except KeyboardInterrupt as error:
            interrupts.append(error)
            if proc.returncode is not None:
                return True
            timeout = max(0, deadline - time.monotonic())
        except (OSError, subprocess.TimeoutExpired):
            return False
    return False


def _reap_workers(workers, report, primary_error, interrupts):
    """Reap each owned child after EOF, preserving any earlier failure."""
    problems, unreaped = [], []
    if report.get("pipe_close_error"):
        problems.append("failed to close all pipes")

    for device, proc in workers.items():
        if not _wait_process(proc, interrupts):
            # One escalation per child. A failed kill can race a normal exit,
            # so still try the final wait and record its actual status.
            try:
                proc.kill()
            except OSError:
                problems.append(f"failed to kill worker on device {device}")
            except KeyboardInterrupt as error:
                interrupts.append(error)
            if not _wait_process(proc, interrupts):
                unreaped.append(device)
        report["workers"].setdefault(str(device), {"pid": proc.pid})["exit"] = proc.returncode

    if unreaped:
        problems.append(f"unable to reap all workers, unreaped devices: {unreaped}")
    if primary_error is not None:
        if interrupts:
            problems.append("KeyboardInterrupt during worker shutdown")
        for problem in problems:
            primary_error.add_note(problem)
    elif interrupts:
        for problem in problems:
            interrupts[0].add_note(problem)
        raise interrupts[0]
    elif problems:
        raise RuntimeError(", ".join(problems))


def samples_from(path, device):
    rows = []
    with path.open("rb") as source:
        for line in source:
            if line.startswith(b"NPROG1 "):
                _, stamp, tiles, duty = line.split()
                rows.append((int(stamp), device, int(tiles), int(duty)))
    return rows


def summarize_arrival(batch, trace, samples, devices, *, macs_per_tile=8 * 16 * 4096):
    """Audit the common hold from earliest HTTP start to the last first chunk."""
    if not batch or any(x.get("ok") is not True or type(x.get("start_ns")) is not int
                        or type(x.get("first_ns")) is not int
                        or not 0 <= x["start_ns"] < x["first_ns"] for x in batch):
        return dict(ok=False, error="invalid_arrival")
    start = min(x["start_ns"] for x in batch)
    end = max(x["first_ns"] for x in batch)
    # A worker report with the same timestamp as dispatch might predate
    # the zero grant. Only consider observations strictly after dispatch.
    summary = summarize_overlap(dict(first_ns=start, last_ns=end),
                                (row for row in samples if row[0] > start), devices,
                                macs_per_tile=macs_per_tile)
    # Do not let an earlier batch's hold stand in for a missing marker.
    # An arrival scrape can legitimately precede the HTTP thread's start.
    boundaries = {"baseline", "drain", "abort", "warmup", "all", "even", "odd",
                  "hold", "return", "final", "idle", "idle-check"}
    hold = None
    previous = -1
    for i, row in enumerate(trace):
        if (not isinstance(row, (tuple, list)) or len(row) != 4
                or type(row[0]) is not int or row[0] < previous
                or not isinstance(row[1], str)):
            return dict(ok=False, error="invalid_trace", sampled=summary)
        previous = row[0]
        if row[0] <= start:
            if row[1] == "request":
                hold = i
            elif row[1] in boundaries:
                hold = None
        elif row[0] < end and (row[1] == "request" or row[1] in boundaries):
            return dict(ok=False, error="interrupted_arrival", sampled=summary)
    if hold is None:
        return dict(ok=False, error="missing_arrival_hold", sampled=summary)
    grants = [row[2] for row in trace[hold:] if row[0] < end]
    unsafe = sum(not isinstance(grant, list) or len(grant) != len(devices)
                 or any(type(d) is not int or d != 0 for d in grant) for grant in grants)
    ok = bool(grants) and not unsafe and summary["ok"] and all(
        v["coverage"] >= .75 and v["duty_zero_fraction"] == 1 and v["delta_tiles"] == 0
        for v in summary["per_device"].values())
    return dict(ok=ok, hold_ns=trace[hold][0], start_ns=start, last_first_ns=end,
                nonzero_or_invalid_grants=unsafe, sampled=summary)


def run_window(root, exe, devices, request, available, metrics, *, panel_mode=None,
               rows=None, cols=None, limits=None, settle_seconds=0, first_token_events=False,
               decode=False, drain_events=False, pipe=False, attempt_timing=False):
    """Call request(i) for a pre-agreed sequence of synthetic streams.

    Select panel_mode="square" (default), "wide" or "compact", or supply
    explicit rows and cols. Only the peer profile sets the worker dimensions.
    With first_token_events=True call request(i, events) instead. Pass one
    fresh event per stream to run_once(first_token_event=events[j]).
    By default hold through confirmed completion. Set decode=True only
    for an explicit experiment after the idle test, with first-token events.
    Pass pipe=True with drain_events=True for a dedicated NIF1 stdin per
    worker. A single RequestGate still publishes each group decision.
    For a separate four-worker diagnostic, attempt_timing=True records
    NHIT1 stages and enables sampled CUDA timing. Keep control runs untimed.
    request returns a list of simultaneous run_once reports for one batch.
    If using request_id, allocate a separate ID for every attempted stream,
    including warm-up, both parallel slots and the post-check.
    available(n) must abort on loss of the lease or unexpected demand.
    The controller gets no permission to alter inference or terminate clients.
    """
    require(sys.platform == "linux" and os.geteuid() != 0, "use a non-root Linux worker")
    require(1 <= len(devices) <= 8 and all(type(d) is int and d >= 0 for d in devices)
            and len(set(devices)) == len(devices), "invalid GPU list")
    require(type(settle_seconds) is int and 0 <= settle_seconds <= 15, "invalid baseline settling time")
    require(type(first_token_events) is bool, "invalid first token option")
    require(type(decode) is bool and (not decode or first_token_events),
            "decode requires first-token events")
    require(type(drain_events) is bool, "invalid drain option")
    require(type(pipe) is bool and (not pipe or drain_events), "pipe requires drain events")
    require(type(attempt_timing) is bool and (not attempt_timing or (drain_events and len(devices) == 4)),
            "attempt timing requires TP4 drain events")
    geometry = FleetGeometry.select(panel_mode=panel_mode, rows=rows, cols=cols)
    root, exe = Path(root).resolve(), Path(exe).resolve(strict=True)
    root.mkdir(mode=0o700)
    deadline = time.monotonic() + 94
    report = {"settle_seconds": settle_seconds, "devices": devices, **asdict(geometry),
              "first_token_events": first_token_events, "calls": [], "phases": [], "trace": [],
              "workers": {}, "finished": False, "pool_acceptance_checked": False}
    report.update(decode=decode, drain_events=drain_events, pipe=pipe, drains=[], frames=[])
    if attempt_timing:
        report["attempt_timing"] = True
    workers, peers, writers = {}, {}, {}
    shutdown_interrupts = []
    collector = Collector()

    def save():
        (root / "result.json").write_text(json.dumps(report), encoding="ascii")

    def snapshot(allowed=0):
        require(time.monotonic() < deadline, "test deadline")
        available(allowed)
        for d, p in workers.items():
            require(p.poll() is None and not peers[d].error, "worker/peer failure")
        s = collector.observe(read_metrics(metrics, .22))
        require(s.running + s.waiting <= allowed, "unexpected scheduler activity")
        require(s.kv_fraction is None or s.kv_fraction < .85, "memory pressure")
        return s

    def wait_for_readers():
        # CUDA discovery precedes the console. Do not accumulate grants in
        # any FIFO while waiting for the slowest worker to start.
        waiting = set(devices)
        until = time.monotonic() + 10
        while waiting:
            require(time.monotonic() < until, "pipe startup timeout")
            s = snapshot()
            require(not (s.prefill or s.decoding), "foreign work")
            for d in tuple(waiting):
                with (root / str(d) / "output").open("rb") as log:
                    row = next((r for r in log if r.startswith(b"NPROG1 ") and r.endswith(b"\n")), None)
                if row:
                    _, stamp, tiles, duty = row.split()
                    require(int(stamp) > 0 and int(tiles) == 0 and int(duty) in (-1, 0),
                            "unexpected work before first pipe grant")
                    waiting.remove(d)
            if waiting:
                time.sleep(.06)

    def close_channels():
        # A first close can happen on an abort, before the final cleanup.
        # Defer errors until every owned process has had its bounded wait.
        try:
            channels.close()
        except OSError:
            report["pipe_close_error"] = True
        except KeyboardInterrupt as error:
            shutdown_interrupts.append(error)

    def send(duties, reason, snap, release=False):
        start = time.perf_counter_ns()
        frames = {}
        failure = None
        for d, w in writers.items():
            try:
                frames[str(d)] = w.send(Decision(duties.get(d, 0), release, reason))
            except OSError as exc:
                if pipe:
                    # A split decision is terminal. Withdraw every permit,
                    # including a grant just written to an earlier device.
                    report["pipe_error"] = dict(device=d, reason=reason, error=type(exc).__name__)
                    close_channels()
                    raise
                failure = exc
        if failure is not None:
            raise failure
        end = time.perf_counter_ns()
        duty = [duties.get(d, 0) for d in devices]
        report["trace"].append([end, reason, duty, asdict(snap) if snap else None])
        if drain_events and frames:
            report["frames"].append(dict(start_ns=start, end_ns=end, duty=duty,
                                         reason=reason, sequences=frames))
        return frames

    def phase(label, enabled, duration):
        start = time.perf_counter_ns()
        mask = {d: 1000 for d in enabled}
        while (time.perf_counter_ns() - start) / 1e9 < duration:
            snap = snapshot()
            require(not (snap.prefill or snap.decoding), "foreign work")
            send(mask, label, snap)
            time.sleep(.06)
        report["phases"].append(dict(name=label, enabled=list(enabled), first_ns=start + 200_000_000,
                                     last_ns=time.perf_counter_ns()))

    gate = None
    # Keep diagnostic fields out of all intermediate saves, including group 7.
    end_phases = {}

    def publish(action, epoch, sample):
        before = time.perf_counter_ns()
        # Do not immediately overwrite the exact request frame with a zero
        # heartbeat. No sleep or acknowledgement is on the dispatch path.
        if (drain_events and not action.permille and not action.release
                and action.reason != "request" and report["frames"]
                and report["frames"][-1]["reason"] == "request"
                and before - report["frames"][-1]["end_ns"] < 30_000_000):
            return
        seq = send({d: action.permille for d in devices}, action.reason, sample, action.release)
        after = time.perf_counter_ns()
        if action.reason == "request":
            report["drains"].append(dict(epoch=epoch, publish_start_ns=before,
                                         inhibit_published_ns=after, sequences=seq, workers=[]))

    def stop_workers():
        try:
            (root / "stop").touch()
            return
        except KeyboardInterrupt as error:
            shutdown_interrupts.append(error)
        except OSError:
            pass
        for proc in workers.values():
            try:
                if proc.poll() is None:
                    proc.terminate()
            except KeyboardInterrupt as error:
                shutdown_interrupts.append(error)
            except OSError:
                # Final bounded waits still apply to this child.
                pass

    def drain(count):
        quiet = 0
        for polls in range(1, 29):
            s = snapshot(count)
            send({}, "drain", s)
            quiet = 0 if s.running or s.waiting or s.prefill or s.decoding else quiet + 1
            if quiet == 3:
                return polls
            time.sleep(.06)
        raise RuntimeError("no idle confirmation")

    def stream(index, count):
        # Authorize the test window before generating a synthetic arrival.
        # There is no scrape between request entry and the initial hold.
        snapshot()
        events = tuple(threading.Event() for _ in range(count)) if first_token_events else ()
        if gate:
            group = gate.arrive(count)
            entered = group[0].request_in_ns
            require(not gate.failed, "failed to inhibit workers")
            report["drains"][-1]["request_in_ns"] = entered
        else:
            entered = time.perf_counter_ns()
        with ThreadPoolExecutor(max_workers=1) as pool:
            callback_ns = None
            request_return_ns = None

            def invoke():
                nonlocal callback_ns, request_return_ns
                callback_ns = time.perf_counter_ns()
                result = request(index, events) if events else request(index)
                request_return_ns = time.perf_counter_ns()
                return result

            dispatch_ns = time.perf_counter_ns()
            future = pool.submit(invoke)
            try:
                while not future.done():
                    if gate:
                        for ticket, event in zip(group, events):
                            if event.is_set():
                                gate.payload(ticket)
                        action = gate.observe(lambda: snapshot(count), raise_on_error=True)
                        require(not gate.failed and action.reason != "signal-error", "control failure")
                    else:
                        s = snapshot(count)
                        report["trace"].append([time.perf_counter_ns(), "baseline", [], asdict(s)])
                    time.sleep(.06)
                future_seen_ns = time.perf_counter_ns()
                batch = future.result()
            except BaseException:
                # The executor drains HTTP while all grants are already revoked.
                if workers:
                    stop_workers()
                    if pipe:
                        close_channels()
                    else:
                        send({}, "abort", None)
                raise
        for result in batch:
            result["request_in_ns"] = entered
            if gate:
                result["epoch"] = group[0].epoch
            # A request callback can delegate to another process or host. Save
            # raw boundaries and client-local TTFT. Only a pinned final capture
            # can support the cross-producer interval in fleet_timebase.
            result.pop("entry_ttft_ms", None)
        report["calls"].append(dict(index=index, dispatch_ns=dispatch_ns,
                                    callback_ns=callback_ns, controlled=bool(gate), batch=batch))
        save_begin_ns = time.perf_counter_ns()
        save()
        save_end_ns = time.perf_counter_ns()
        require(len(batch) == count and all(x.get("ok") and x["itl_est_ms"] for x in batch),
                "stream failed")
        require(request_binding(report["calls"]) != "invalid", "invalid request ID binding")
        require(all(event.is_set() for event in events), "missing first token event")
        drain_begin_ns = time.perf_counter_ns()
        drain_polls = drain(count)
        drain_end_ns = time.perf_counter_ns()
        if gate:
            for ticket in group:
                gate.end(ticket)
            report["drains"][-1]["request_end_ns"] = time.perf_counter_ns()
            # Drain the previous request and observe a real idle interval.
            start = time.monotonic()
            while time.monotonic() - start < 1.0:
                dec = gate.observe(snapshot, raise_on_error=True)
                require(not gate.failed and dec.reason != "signal-error", "control failure")
                time.sleep(.06)
        else:
            # Match the inter-batch gap even while no worker is running.
            time.sleep(1.)
        if gate and index in (4, 5, 6):
            end_phases[index] = dict(
                request_return_ns=request_return_ns, future_seen_ns=future_seen_ns,
                save_begin_ns=save_begin_ns, save_end_ns=save_end_ns,
                drain_begin_ns=drain_begin_ns, drain_end_ns=drain_end_ns,
                drain_polls=drain_polls)
        return batch

    try:
        stream(0, 1)
        # Match the otherwise asymmetric warm-up and pause exercises that
        # occur between the baseline batch and the first controlled stream.
        until = time.monotonic() + settle_seconds
        while time.monotonic() < until:
            s = snapshot()
            require(not (s.prefill or s.decoding), "foreign work")
            time.sleep(.06)
        pos = len(report["trace"])
        stream(1, 1)
        stream(2, 1)
        baseline = [s for _, reason, _, s in report["trace"][pos:] if reason == "baseline"]
        itls = [s["itl_ms"] for s in baseline if s["decoding"] and s["itl_ms"]]
        ttfts = [s["ttft_ms"] for s in baseline if s["ttft_ms"]]
        stream(3, 2)
        report["baseline_itl_samples"] = len(itls)
        # One latency budget applies even under contention. A different
        # budget under heavy load would permit latency inflation.
        limits = limits or dict(itl_ms=statistics.median(itls) * 1.12 if itls else None,
                                ttft_ms=max(ttfts) * 1.25 if ttfts else None)
        report["limits"] = limits
        with ExitStack() as stack, ExitStack() as channels:
            primary_error = None
            try:
                for d in devices:
                    snapshot()
                    work = root / str(d)
                    peer = peers[d] = stack.enter_context(Peer(
                        work, d, geometry.cols, rows=geometry.rows, panel_mode=geometry.panel_mode))
                    if pipe:
                        writer = channels.enter_context(InferencePipe().owned())
                        # Each pipe owns its own startup trim. It is not a
                        # fleet request and must not enter the group trace.
                        require(writer.sequence == 1, "missing initial trim")
                        control = ["--inference-pipe"]
                    else:
                        writer = stack.enter_context(Writer(work / "state").owned())
                        control = ["--inference-state", writer.path]
                    writers[d] = writer
                    log = stack.enter_context((work / "output").open("xb"))
                    cmd = [exe, "--config", peer.profile, "--progress", *control, "--stop-file", root / "stop"]
                    if drain_events:
                        cmd.append("--drain-events")
                    if attempt_timing:
                        cmd.append("--attempt-timing")
                    workers[d] = subprocess.Popen(
                        cmd, cwd=work, stdin=writer.reader if pipe else subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT,
                        env=dict(os.environ, NEURO_MAX_SECONDS="80", NEURO_MAX_ATTEMPTS="",
                                 RAYON_NUM_THREADS="2"))
                    report["workers"][str(d)] = {"pid": workers[d].pid}
                    if pipe:
                        writer.child_started()
                if pipe:
                    wait_for_readers()
                phase("warmup", devices, 3.)
                phase("all", devices, 1.)
                if len(devices) > 1:
                    phase("even", devices[::2], .95)
                    phase("odd", devices[1::2], .95)
                phase("hold", [], .9)
                phase("return", devices, .95)
                gate = RequestGate(publish, Policy(**limits), decode=decode, clock=time.perf_counter_ns)
                stream(4, 1)
                stream(5, 1)
                stream(6, 2)
                phase("final", devices, .95)
            except BaseException as error:
                primary_error = error
                raise
            finally:
                if pipe:
                    report["pipe_shutdown_ns"] = time.perf_counter_ns()
                stop_workers()
                close_channels()
                _reap_workers(workers, report, primary_error, shutdown_interrupts)
        samples = []
        for d in devices:
            log = root / str(d) / "output"
            samples.extend(samples_from(log, d))
            last = log.read_bytes().strip().splitlines()[-1]
            counters = [int(x) for x in re.findall(rb"\d+", last)]
            peer = peers[d]
            report["workers"][str(d)].update(receipts=peer.receipts, error=peer.error, counters=counters)
            require(not peer.error and workers[d].returncode == 0 and len(counters) == 9
                    and counters[0] == 1 and counters[1] > 0
                    and counters[2] == counters[1] * geometry.tiles_per_attempt
                    and counters[3] == counters[4] == counters[5] == len(peer.receipts) and not any(counters[6:]), "bad worker counters")
        for p in report["phases"]:
            p["summary"] = summarize_overlap(p, samples, devices, macs_per_tile=geometry.macs_per_tile)
        for call in report["calls"]:
            if call["controlled"]:
                call["arrival"] = summarize_arrival(call["batch"], report["trace"], samples, devices,
                                                    macs_per_tile=geometry.macs_per_tile)
                for res in call["batch"]:
                    res["overlap"] = summarize_overlap(res, samples, devices,
                                                       macs_per_tile=geometry.macs_per_tile)
        if drain_events:
            try:
                report["drains"] = read_drains(root, report)
            except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
                # A missing drain sample must not invalidate an independent proof.
                report["drain_error"] = type(error).__name__
        workers.clear()
        writers.clear()  # The post-check runs after every Writer.owned() has exited.
        gate = None
        stream(7, 1)
        valid = all(p["summary"]["ok"] and all(
            (v["delta_tiles"] > 0) == (int(d) in p["enabled"])
            for d, v in p["summary"]["per_device"].items())
            for p in report["phases"] if p["name"] != "warmup")
        for call in report["calls"]:
            if call["controlled"]:
                valid = valid and call["arrival"]["ok"]
                for res in call["batch"]:
                    summary = res["overlap"]
                    valid = valid and summary["ok"] and all(
                        v["coverage"] >= .75 and not v["duty_lost_fraction"] and not v["duty_ungated_fraction"]
                        for v in summary["per_device"].values())
        # Keep independent proof verification available on a missing ACK.
        report["measurement_valid"] = valid and (not pipe or "drain_error" not in report)
        for index, phases in end_phases.items():
            report["calls"][index]["end_phases"] = phases
        report["finished"] = True
        return report
    finally:
        save()
