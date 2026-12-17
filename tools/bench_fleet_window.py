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
import time

if __package__:
    from .bench_pearl_peer import Peer
    from .bench_vllm_residual import summarize_overlap
    from .inference_control import Decision, Policy, Writer
    from .vllm_signals import Collector, read_metrics
else:
    from bench_pearl_peer import Peer
    from bench_vllm_residual import summarize_overlap
    from inference_control import Decision, Policy, Writer
    from vllm_signals import Collector, read_metrics


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def samples_from(path, device):
    rows = []
    with path.open("rb") as source:
        for line in source:
            if line.startswith(b"NPROG1 "):
                _, stamp, tiles, duty = line.split()
                rows.append((int(stamp), device, int(tiles), int(duty)))
    return rows


def run_window(root, exe, devices, request, available, metrics, *, cols=1024, limits=None, settle_seconds=0):
    """Call request(i) for a pre-agreed sequence of synthetic streams.

    request returns a list of simultaneous run_once reports for one batch.
    available(n) must abort on loss of the lease or unexpected demand.
    The controller gets no permission to alter inference or terminate clients.
    """
    require(sys.platform == "linux" and os.geteuid() != 0, "use a non-root Linux worker")
    require(1 <= len(devices) <= 8 and all(type(d) is int and d >= 0 for d in devices)
            and len(set(devices)) == len(devices), "invalid GPU list")
    require(type(settle_seconds) is int and 0 <= settle_seconds <= 15, "invalid baseline settling time")
    root, exe = Path(root).resolve(), Path(exe).resolve(strict=True)
    root.mkdir(mode=0o700)
    deadline = time.monotonic() + 94
    report = {"settle_seconds": settle_seconds, "devices": devices, "cols": cols, "calls": [], "phases": [], "trace": [],
              "workers": {}, "finished": False, "pool_acceptance_checked": False}
    workers, peers, writers = {}, {}, {}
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

    def send(duties, reason, snap):
        for d, w in writers.items():
            w.send(Decision(duties.get(d, 0), False, reason))
        report["trace"].append([time.perf_counter_ns(), reason, [duties.get(d, 0) for d in devices],
                                asdict(snap) if snap else None])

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

    policy = None

    def stop_workers():
        try:
            (root / "stop").touch()
        except OSError:
            for proc in workers.values():
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass

    def drain(count):
        quiet = 0
        for _ in range(28):
            s = snapshot(count)
            send({}, "drain", s)
            quiet = 0 if s.running or s.waiting or s.prefill or s.decoding else quiet + 1
            if quiet == 3:
                return
            time.sleep(.06)
        raise RuntimeError("no idle confirmation")

    def stream(index, count):
        nonlocal policy
        snapshot()
        if policy:
            # The caller knows the arrival before scheduler metrics are exported.
            send({}, "request", None)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(request, index)
            try:
                while not future.done():
                    s = snapshot(count)
                    if policy:
                        fields = asdict(s)
                        # A zero-running scrape inside our open stream cannot confer
                        # an idle grant. Missing measurements always mean a hold.
                        fields["running"] = max(1, s.running)
                        decision = policy.update(now=time.monotonic(), **fields)
                        send({d: decision.permille for d in devices}, decision.reason, s)
                    else:
                        report["trace"].append([time.perf_counter_ns(), "baseline", [], asdict(s)])
                    time.sleep(.06)
                batch = future.result()
            except BaseException:
                # The executor drains HTTP while all grants are already revoked.
                if workers:
                    stop_workers()
                    send({}, "abort", None)
                raise
        report["calls"].append(dict(index=index, controlled=bool(policy), batch=batch))
        save()
        require(len(batch) == count and all(x.get("ok") and x["itl_est_ms"] for x in batch),
                "stream failed")
        drain(count)
        if policy:
            # Drain the previous request and observe a real idle interval.
            start = time.monotonic()
            while time.monotonic() - start < 1.0:
                s = snapshot()
                dec = policy.update(now=time.monotonic(), **asdict(s))
                send({d: dec.permille for d in devices}, dec.reason, s)
                time.sleep(.06)
        else:
            # Match the inter-batch gap even while no worker is running.
            time.sleep(1.)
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
        with ExitStack() as stack:
            try:
                for d in devices:
                    snapshot()
                    work = root / str(d)
                    peer = peers[d] = stack.enter_context(Peer(work, d, cols))
                    writer = writers[d] = stack.enter_context(Writer(work / "state").owned())
                    log = stack.enter_context((work / "output").open("xb"))
                    cmd = [exe, "--config", peer.profile, "--progress", "--inference-state",
                           writer.path, "--stop-file", root / "stop"]
                    workers[d] = subprocess.Popen(
                        cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                        env=dict(os.environ, NEURO_MAX_SECONDS="80", NEURO_MAX_ATTEMPTS="",
                                 RAYON_NUM_THREADS="2"))
                    report["workers"][str(d)] = {"pid": workers[d].pid}
                phase("warmup", devices, 3.)
                phase("all", devices, 1.)
                if len(devices) > 1:
                    phase("even", devices[::2], .95)
                    phase("odd", devices[1::2], .95)
                phase("hold", [], .9)
                phase("return", devices, .95)
                policy = Policy(**limits)
                stream(4, 1)
                stream(5, 1)
                stream(6, 2)
                phase("final", devices, .95)
            finally:
                stop_workers()
                reap_errors = []
                for d, proc in workers.items():
                    try:
                        proc.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired):
                        try:
                            proc.kill()
                            proc.wait(timeout=3)
                        except (OSError, subprocess.TimeoutExpired):
                            reap_errors.append(d)
                    report["workers"][str(d)]["exit"] = proc.returncode
                require(not reap_errors, "unable to reap all workers")
        samples = []
        for d in devices:
            log = root / str(d) / "output"
            samples.extend(samples_from(log, d))
            last = log.read_bytes().strip().splitlines()[-1]
            counters = [int(x) for x in re.findall(rb"\d+", last)]
            peer = peers[d]
            report["workers"][str(d)].update(receipts=peer.receipts, error=peer.error, counters=counters)
            require(not peer.error and workers[d].returncode == 0 and len(counters) == 9
                    and counters[0] == 1 and counters[1] > 0 and counters[2] == counters[1] * 8 * cols
                    and counters[3] == counters[4] == counters[5] == len(peer.receipts) and not any(counters[6:]), "bad worker counters")
        for p in report["phases"]:
            p["summary"] = summarize_overlap(p, samples, devices)
        for call in report["calls"]:
            if call["controlled"]:
                for res in call["batch"]:
                    res["overlap"] = summarize_overlap(res, samples, devices)
        workers.clear()
        writers.clear()  # The post-check runs after every Writer.owned() has exited.
        policy = None
        stream(7, 1)
        valid = all(p["summary"]["ok"] and all(
            (v["delta_tiles"] > 0) == (int(d) in p["enabled"])
            for d, v in p["summary"]["per_device"].items())
            for p in report["phases"] if p["name"] != "warmup")
        for call in report["calls"]:
            if call["controlled"]:
                for res in call["batch"]:
                    summary = res["overlap"]
                    valid = valid and summary["ok"] and all(
                        v["coverage"] >= .75 and not v["duty_lost_fraction"] and not v["duty_ungated_fraction"]
                        for v in summary["per_device"].values())
        report["measurement_valid"] = valid
        report["finished"] = True
        return report
    finally:
        save()
