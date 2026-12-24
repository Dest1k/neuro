# SPDX-License-Identifier: MIT
"""One-shot experimental entrypoint. Bind KIT1 in the model's own namespace.

Run as python3 -IB boot400.py /absolute/kit1 <original Q command arguments>.
No service control, retry, model imports, networking changes or GPU operations.
"""
import json
import math
import os
from pathlib import Path
import sys
import time


def capture(reader, stream, clock, observe, origin, deadline):
    # Reuse one socket and sequence across all slices. Reports are available
    # during the run, so restoring C need not wait for the capture limit.
    while clock() < deadline:
        begin = time.monotonic_ns()
        report = observe(reader, origin, min(deadline, clock() + 1_000_000_000))
        if report["packets"] or report["outcome"] != "deadline":
            report["slice_start_ns"] = begin - origin
            print(json.dumps(report, separators=(",", ":")), file=stream, flush=True)
        if report["outcome"] != "deadline":
            return 1
    print('{"event":"end","state":"HOLD"}', file=stream, flush=True)
    return 0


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
            print(json.dumps(dict(event="bound", state="HOLD", generation=generation,
                                  origin_monotonic_ns=origin)), file=stream, flush=True)
            if os.fork() == 0:
                try:
                    code = capture(reader, stream, _boottime_ns, _observe, origin, deadline)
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
