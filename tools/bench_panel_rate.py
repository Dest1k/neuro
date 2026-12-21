#!/usr/bin/env python3
"""Measure an isolated NEURO CUDA worker under an existing GPU lease.

This is a fixed v3 loopback job with a target of one. No public submissions.
"""
import argparse
import hashlib
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from itertools import pairwise
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_inference import miner_report, notify
else:
    from .bench_inference import miner_report, notify

WIDTHS = (1024, 2048, 4096, 5120, 8192, 16384)
HEIGHTS = (1024, 1536, 2048, 4096, 8192)
COMPACT = (1536, 5120)
GEO1 = (1536, 6016)


def _control():
    # Standalone measurements do not need the controller or its metric collectors.
    if __package__:
        from . import inference_control
    else:
        import inference_control
    return inference_control


@contextmanager
def _full_grant(path):
    # Exclusive, isolated rate test only. Never share this with an inference service.
    with _control().Writer(path).owned() as writer, _heartbeat(writer):
        yield


@contextmanager
def _heartbeat(writer, proc=None):
    grant = _control().Decision(1000, False, "fixed-rate-test")
    stop = threading.Event()
    errors = []
    status = dict(pipe_closed_at_exit=False)

    def heartbeat():
        try:
            while not stop.wait(.06):
                writer.send(grant)
        except Exception as error:
            # A final write can race a clean exit while communicate drains stdout.
            if isinstance(error, BrokenPipeError) and proc is not None and proc.poll() == 0:
                status["pipe_closed_at_exit"] = True
            else:
                errors.append(error)

    writer.send(grant)
    thread = threading.Thread(target=heartbeat)
    thread.start()
    try:
        yield status
    finally:
        stop.set()
        thread.join()
    if errors:
        raise RuntimeError("lost full duty heartbeat") from errors[0]


def supported(rows, cols, wide, batch, compact, controlled=False, experimental_gb202geo1=False):
    if type(rows) is not int or type(cols) is not int:
        return False
    if experimental_gb202geo1:
        return ((rows, cols) == GEO1 and not wide and not compact and
                (batch or controlled) and not (batch and controlled))
    if controlled and (batch or not compact):
        return False
    if rows not in HEIGHTS or cols not in WIDTHS:
        return False
    if compact or rows == 1536 or cols == 5120:
        return (batch or controlled) and not wide and (rows, cols) == COMPACT
    if wide or batch:
        return (rows, cols) == (1024, 8192)
    return rows == 1024 or cols == 8192


def steady_work(output, seconds, warmup, rows, cols, final_tiles, *, controlled=False, pipe_sequence=None):
    """Compare completed attempts on the worker's own monotonic clock."""
    if b"NPIPE" in output:
        raise ValueError("control pipe failed before worker exit")
    records = []
    per_attempt = rows * cols // 128
    for line in output.splitlines():
        if not line.startswith(b"NPROG1"):
            continue
        fields = line.split()
        if len(fields) != 4 or fields[0] != b"NPROG1":
            raise ValueError("invalid worker progress")
        stamp, tiles, duty = map(int, fields[1:])
        starting = controlled and not records and not tiles and duty in (-1, 0)
        if not starting and duty != (1000 if controlled else -2):
            raise ValueError("unexpected worker duty")
        if (stamp < 0 or tiles < 0 or tiles > final_tiles or tiles % per_attempt or
                records and (stamp <= records[-1][0] or tiles < records[-1][1])):
            raise ValueError("inconsistent progress counters")
        records.append((stamp, tiles))
    if not records:
        raise ValueError("missing progress counters")
    if controlled:
        events = [line.split() for line in output.splitlines() if line.startswith((b"NRESUME", b"NDRAIN"))]
        ack = 0
        if pipe_sequence is not None and len(events) == 2:
            # Startup hold #1 can expire during CUDA initialization. No other hold is valid.
            initial = events.pop(0)
            if (len(initial) != 7 or initial[:2] != [b"NDRAIN1", b"1"]
                    or initial[3:6] != [b"0"] * 3 or not 0 < int(initial[2]) <= int(initial[6])):
                raise ValueError("invalid initial pipe hold")
            ack = int(initial[6])
        if (len(events) != 1 or len(events[0]) != 5 or events[0][0] != b"NRESUME1"
                or events[0][-1] != b"0" or not 0 < int(events[0][3]) <= int(events[0][2])
                or ack > int(events[0][3])
                or pipe_sequence is not None and not 2 <= int(events[0][1]) <= pipe_sequence
                or any(b[0] - a[0] > 250_000_000 for a, b in pairwise(records))):
            raise ValueError("interrupted full grant")
    origin = records[0][0]
    start = origin + warmup * 1_000_000_000
    end = origin + seconds * 1_000_000_000
    points = [(stamp, tiles) for stamp, tiles in records if start <= stamp < end]
    if (len(points) < 2 or points[0][0] - start > 250_000_000 or
            end - points[-1][0] > 250_000_000 or records[-1][0] >= end + 250_000_000):
        raise ValueError("incomplete steady window")
    (lo, initial), (hi, final) = points[0], points[-1]
    duration = (hi - lo) / 1e9
    return dict(warmup_seconds=warmup, start_s=(lo - origin) / 1e9, end_s=(hi - origin) / 1e9,
                samples=len(points), seconds=duration, attempts=(final - initial) // per_attempt,
                checked_tiles=final - initial, th_s=(final - initial) * 128 * 4096 / 1e12 / duration)


def shape_record(output, rows, cols, batch, controlled, pipe, timing):
    # Compare the actual wire representation. int() also accepts +1, -0 and 1_536.
    lines = output.splitlines()
    records = [(i, line) for i, line in enumerate(lines) if line.lstrip().startswith(b"NSHAPE")]
    if len(records) != 1:
        raise ValueError("missing or duplicate NSHAPE1 record")
    index, record = records[0]
    flags = (batch, controlled, pipe, timing)
    if any(type(value) is not bool for value in flags):
        raise ValueError("invalid NSHAPE1 mode flags")
    expected = f"NSHAPE1 {rows} {cols} " + " ".join(str(int(v)) for v in flags)
    if record != expected.encode("ascii"):
        raise ValueError("invalid or inconsistent NSHAPE1 geometry or mode")
    if any(line.startswith((b"NPROG", b"NDRAIN", b"NRESUME", b"NPIPE", b"NSTEP"))
           for line in lines[:index]):
        raise ValueError("late NSHAPE1 record")
    return {"rows": rows, "cols": cols, "batch": batch, "controlled": controlled,
            "pipe": pipe, "timing": timing}


def measure(exe, seconds, device, cols, wide=False, rows=1024, batch=False, compact=False, warmup=None,
            controlled=False, timing=False, pipe=False, experimental_gb202geo1=False, shape_report=False,
            *, host_marks=False):
    if host_marks and not timing:
        raise ValueError("host marks require attempt profiling")
    if shape_report and not experimental_gb202geo1:
        raise ValueError("shape-report requires experimental GB202GEO1")
    if pipe and not controlled:
        raise ValueError("pipe requires controlled mode")
    if timing and not controlled:
        raise ValueError("attempt profiling requires controlled mode")
    if controlled and warmup is None:
        raise ValueError("controlled rate requires warmup")
    if warmup is not None and (type(warmup) is not int or not 0 <= warmup <= seconds - 2):
        raise ValueError("warmup must leave at least two measured seconds")
    if not 5 <= seconds <= 120 or device < 0 or not supported(
            rows, cols, wide, batch, compact, controlled, experimental_gb202geo1):
        raise ValueError("invalid device, duration or panel shape")
    # Resolve the selected reader before starting a worker. A T-only bundle
    # still requires just its original attempt_profile reader.
    if host_marks:
        if __package__:
            from .host_report import timings
        else:
            from host_report import timings
    elif timing:
        if __package__:
            from .attempt_profile import timings
        else:
            from attempt_profile import timings
    with tempfile.TemporaryDirectory(prefix="neuro-rate-") as directory, \
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        root = Path(directory)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        wallet = "fixture-" + secrets.token_hex(8)
        profile = dict(pool_host="127.0.0.1", pool_port=listener.getsockname()[1],
                       tls=False, wallet=wallet, worker="test", device=device,
                       backend="cuda", rows=1024 if compact else rows, cols=1024 if wide or compact else cols,
                       journal="job.ledger")
        (root / "profile.json").write_text(json.dumps(profile), encoding="ascii")
        cmd = [Path(exe).resolve(strict=True), "--config", "profile.json"]
        if wide:
            cmd.append("--wide")
        if compact:
            cmd.append("--compact")
        if batch:
            cmd.append("--batch")
        if warmup is not None:
            cmd.append("--progress")
        if controlled:
            cmd += ["--inference-pipe"] if pipe else ["--inference-state", "rate.state"]
            cmd.append("--drain-events")
        if timing:
            cmd.append("--attempt-timing")
        if shape_report:
            cmd.append("--shape-report")
        env = dict(os.environ, NEURO_MAX_ATTEMPTS="", NEURO_MAX_SECONDS=str(seconds))
        start = time.perf_counter()
        if pipe:
            control = _control().InferencePipe().owned()
        else:
            control = _full_grant(root / "rate.state") if controlled else nullcontext()
        with control as writer, subprocess.Popen(
                cmd, cwd=root, env=env, stdin=writer.reader if pipe else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                if pipe:
                    writer.child_started()
                # Wait until the worker has initialized and authorized before feeding the pipe.
                with notify(listener, proc, wallet, start + 10), (
                        _heartbeat(writer, proc) if pipe else nullcontext()) as status:
                    output, _ = proc.communicate(timeout=seconds + 8)
                elapsed = time.perf_counter() - start
                if proc.returncode:
                    raise RuntimeError("miner did not exit cleanly")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=4)
        suffix = ".compact1536" if compact else ".wide8192" if wide else ""
        journal = root / ("job.ledger" + suffix)
        if (json.loads((root / "profile.json").read_text(encoding="ascii")) != profile
                or not journal.is_file() or journal.stat().st_size == 0
                or suffix and (root / "job.ledger").exists()):
            raise RuntimeError("expected unchanged profile and separate nonempty journal")
        lines = output.splitlines()
        if not controlled and any(line.startswith((b"NDRAIN", b"NRESUME", b"NPIPE")) for line in lines):
            raise ValueError("unexpected control records")
        steps = [line for line in lines if line.startswith(b"NSTEP")]
        if steps and not timing:
            raise ValueError("unexpected timing data")
        if not host_marks and b"NHOSTMARKS47" in output:
            raise ValueError("unexpected HOSTMARKS47 marker" if timing else "unexpected host profile")
        sample = miner_report(output, elapsed, cols=cols, rows=rows)
        if not sample["attempts"] or elapsed < seconds * .95:
            raise RuntimeError("worker stopped early")
        launch_path = ("experimental_direct_profile" if experimental_gb202geo1 else
                       "compact_preset" if compact else "wide_preset" if wide else "direct_profile")
        sample.update(rows=rows, cols=cols, batch=batch, controlled=controlled, pipe=pipe,
                      configured_seconds=seconds, configured_th_s=sample["th_s"] * elapsed / seconds,
                      experimental_gb202geo1=experimental_gb202geo1,
                      profile_rows=profile["rows"], profile_cols=profile["cols"], launch_path=launch_path,
                      expected_tiles_per_attempt=rows * cols // 128,
                      shape_evidence=launch_path + "_and_exact_tile_counters",
                      independent_shape_proof=False)
        if shape_report:
            sample["worker_shape_record"] = shape_record(output, rows, cols, batch, controlled, pipe, timing)
            sample["worker_shape_record_verified"] = True
        elif any(line.lstrip().startswith(b"NSHAPE") for line in lines):
            raise ValueError("unexpected NSHAPE1 record")
        if pipe:
            sample.update(status, pipe_sequence=writer.sequence)
        if host_marks:
            # miner_report already verified the last line. Preserve every byte
            # between the profile marker and that final counter record.
            body, sep, counters = output.removesuffix(b"\n").rpartition(b"\n")
            if not counters.strip() or b"NSTEP" in counters or b"NHOSTMARKS47" in counters:
                raise ValueError("invalid host profile boundary")
            sample["timing"], sample["nstep_lines"], sample["host_profile"] = timings(
                body + sep, sample["attempts"], expected="HOSTMARKS47")
        elif timing:
            sample["timing"] = timings(output, sample["attempts"])
            sample["nstep_lines"] = [line.decode("ascii") for line in steps]
        if warmup is not None:
            sample["steady"] = steady_work(output, seconds, warmup, rows, cols, sample["checked_tiles"],
                                           controlled=controlled, pipe_sequence=sample.get("pipe_sequence"))
        return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miner", required=True, type=Path)
    parser.add_argument("--expected-sha256", help="match a separately recorded build digest before launch")
    parser.add_argument("--rows", type=int, choices=HEIGHTS)
    parser.add_argument("--cols", type=int, nargs="+", choices=WIDTHS + (GEO1[1],))
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--wide", action="store_true", help="use --wide for the 8192-column runs")
    parser.add_argument("--compact", action="store_true", help="use 1536x5120 from a square profile")
    parser.add_argument("--controlled", action="store_true", help="isolated full grant with --compact and --warmup")
    parser.add_argument("--pipe", action="store_true", help="send --controlled NIF1 grants over stdin")
    parser.add_argument("--attempt-timing", action="store_true", help="profile the controlled run (CUDA by default)")
    parser.add_argument("--host-marks", action="store_true",
                        help="expect HOSTMARKS47 host-only output with --attempt-timing")
    parser.add_argument("--batch", action="store_true", help="batch standalone CUDA attempts on a supported panel")
    parser.add_argument("--experimental-gb202geo1", action="store_true",
                        help="use the separately compiled 1536x6016 direct profile")
    parser.add_argument("--shape-report", action="store_true",
                        help="require one NSHAPE1 record from the experimental worker")
    parser.add_argument("--warmup", type=int, help="exclude this many initial seconds from a separate steady rate")
    args = parser.parse_args()
    if args.host_marks and not args.attempt_timing:
        parser.error("--host-marks requires --attempt-timing")
    if args.pipe and not args.controlled:
        parser.error("--pipe requires --controlled")
    if args.attempt_timing and not args.controlled:
        parser.error("--attempt-timing requires --controlled")
    if args.controlled and args.warmup is None:
        parser.error("--controlled requires --warmup")
    if args.shape_report and not args.experimental_gb202geo1:
        parser.error("--shape-report requires --experimental-gb202geo1")
    if args.warmup is not None and not 0 <= args.warmup <= args.seconds - 2:
        parser.error("--warmup must leave at least two measured seconds")
    if args.cols is None and not args.compact and not args.experimental_gb202geo1:
        parser.error("--cols is required unless using --compact or --experimental-gb202geo1")
    args.rows = args.rows or (GEO1[0] if args.experimental_gb202geo1 else COMPACT[0] if args.compact else 1024)
    args.cols = args.cols or [GEO1[1] if args.experimental_gb202geo1 else COMPACT[1]]
    if args.device < 0 or not 5 <= args.seconds <= 120 or len(args.cols) * args.seconds > 240:
        parser.error("use a nonnegative device and 5..120 s per run, at most 240 s total")
    if args.wide and (args.compact or args.rows != 1024):
        parser.error("--wide requires 1024 rows without --compact")
    if any(not supported(args.rows, cols, args.wide and cols == 8192, args.batch, args.compact,
                         args.controlled, args.experimental_gb202geo1) for cols in args.cols):
        parser.error("unsupported mode or shape. 1536x5120 requires --batch or --compact --controlled. "
                     "1536x6016 requires --experimental-gb202geo1 with --batch or --controlled")
    exe = args.miner.resolve(strict=True)
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    if args.expected_sha256 is not None and digest != args.expected_sha256:
        parser.error("miner SHA-256 does not match the selected build")
    results = []
    for cols in args.cols:
        results.append(measure(exe, args.seconds, args.device, cols, args.wide and cols == 8192,
                               rows=args.rows, batch=args.batch, compact=args.compact, warmup=args.warmup,
                               controlled=args.controlled, timing=args.attempt_timing, pipe=args.pipe,
                               experimental_gb202geo1=args.experimental_gb202geo1,
                               shape_report=args.shape_report, host_marks=args.host_marks))
        if hashlib.sha256(exe.read_bytes()).hexdigest() != digest:
            raise RuntimeError("miner changed during measurement")
    medians = {w: statistics.median(r["th_s"] for r in results if r["cols"] == w)
               for w in sorted(set(args.cols))}
    report = {"samples": results, "median_wall_th_s": medians, "device": args.device,
              "rows": args.rows, "batch": args.batch, "controlled": args.controlled,
              "pipe": args.pipe, "experimental_gb202geo1": args.experimental_gb202geo1,
              "executable_sha256": digest, "pool_acceptance_checked": False}
    if args.shape_report:
        report["shape_report"] = True
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
