# SPDX-License-Identifier: MIT
"""One-shot experimental entrypoint. Bind KIT1 in the model's own namespace.

Run as python3 -IB boot400.py /absolute/kit1 <original Q command arguments>.
No service control, retry, model imports, networking changes or GPU operations.
"""
import json
import math
import os
from pathlib import Path
import signal
import sys
import time


def capture(reader, stream, clock, observe, origin, deadline, *, finish=None):
    """Flush complete reader slices. Framing alone never attests coverage."""
    packets = 0
    draining = False
    while clock() < deadline:
        begin = time.monotonic_ns()
        span = 40_000_000 if draining else 1_000_000_000
        report = observe(reader, origin, min(deadline, clock() + span))
        if report["packets"] or report["outcome"] != "deadline":
            report["slice_start_ns"] = begin - origin
            print(json.dumps(report, separators=(",", ":")), file=stream, flush=True)
        if report["outcome"] != "deadline":
            return 1
        packets += report["packets"]
        if finish is not None and finish():
            # A datagram may have become readable across the slice deadline.
            # Do not silently drop it, truncate a report, or attest a backlog.
            if reader.wait_readable(0):
                if draining:
                    return 1
                draining = True
                continue
            draining = False
            break
    # A passive timeout without an external finish request cannot attest EOF.
    if not packets or draining or (finish is not None and
                                   (not finish() or reader.wait_readable(0))):
        return 1
    print('{"event":"end","state":"HOLD"}', file=stream, flush=True)
    return 0


def _child(reader, stream, clock, observe, origin, deadline, generation):
    # Only the capture child installs this handler. Its only effect is a
    # local flag, never an exception, stream operation or model signal.
    requested = False

    def request_end(signum, frame):
        nonlocal requested
        requested = True

    signal.signal(signal.SIGUSR1, request_end)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGUSR1})
    ticks = int(Path("/proc/self/stat").read_bytes().rsplit(b") ", 1)[1].split()[19])
    print(json.dumps(dict(event="bound", state="HOLD", generation=generation,
                          origin_monotonic_ns=origin, capture_pid=os.getpid(),
                          capture_start_ticks=ticks, capture_fd=stream.fileno())),
          file=stream, flush=True)
    return capture(reader, stream, clock, observe, origin, deadline,
                   finish=lambda: requested)


def main():
    directory = Path(sys.argv[1]).resolve(strict=True)
    args = sys.argv[2:]
    seconds = float(os.environ["NEURO_CAPTURE_SECONDS"])
    channel = os.environ["NEURO_BRIDGE244_CHANNEL"]
    generation = int(os.environ["NEURO_BRIDGE244_GENERATION"], 0)
    path = os.environ["NEURO_CAPTURE_PATH"]
    if not math.isfinite(seconds) or not 1e-9 <= seconds <= (2**63 - 1) / 1e9:
        raise ValueError("invalid observation time")
    if not os.path.isabs(path) or ":" in str(directory):
        raise ValueError("invalid observation path")
    flag = "--enable-logging-iteration-details"
    if any(arg.split("=")[0].replace("_", "-") in (
            "--disable-log-stats", "--no-enable-logging-iteration-details")
            or arg.startswith(flag + "=") for arg in args):
        raise ValueError("conflicting statistics options")
    if flag not in args:
        args.append(flag)

    # The operator supplies the verified read-only KIT1 directory. -I keeps
    # the model's Python path out of this small standard-library process.
    sys.path.insert(0, str(directory))
    from reader359 import _boottime_ns, _observe
    from bridge244 import SnapshotReader

    origin = time.monotonic_ns()
    deadline = _boottime_ns() + int(seconds * 1e9)
    with SnapshotReader(channel, generation, engine_index=0) as reader:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            if os.fork() == 0:
                try:
                    code = _child(reader, stream, _boottime_ns, _observe, origin,
                                  deadline, generation)
                except BaseException:
                    code = 1
                os._exit(code)
    # The child retains the bound socket. The original process becomes vLLM
    # and receives the normal service manager signals without a proxy.
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = str(directory) + (os.pathsep + old if old else "")
    os.execvp("vllm", ["vllm", "serve", *args])


if __name__ == "__main__":
    main()
