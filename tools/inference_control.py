#!/usr/bin/env python3
"""Local inference-first admission for one GPU or a tensor-parallel group."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import re
from pathlib import Path
import signal
import sys
import tempfile
import time

if __package__:
    from .vllm_signals import Collector, read_metrics
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from vllm_signals import Collector, read_metrics


@dataclass(frozen=True)
class Decision:
    permille: int
    release: bool
    reason: str


class Policy:
    """Aim for measured latency headroom. Unknown headroom means no probe."""

    def __init__(self, *, ttft_ms=None, itl_ms=None):
        for limit in (ttft_ms, itl_ms):
            if limit is not None and not 0 < limit < math.inf:
                raise ValueError("latency limits must be positive finite milliseconds")
        self.ttft, self.itl = ttft_ms, itl_ms
        self.last = self.idle_since = self.hold_since = None
        self.deadline = self.next_probe = 0.
        self.duty = self.running = self.idle_samples = 0
        self.pressure = False

    def reset_after_error(self):
        new = Policy(ttft_ms=self.ttft, itl_ms=self.itl)
        new.pressure = self.pressure
        new.next_probe = self.next_probe
        return new

    def _hold(self, now, reason, delay=0., release=False):
        self.deadline = max(self.deadline, now + delay)
        self.duty = 0
        if self.hold_since is None:
            self.hold_since = now
        return Decision(0, release or now - self.hold_since > 3, reason)

    def update(self, *, now, running, waiting, ttft_ms, itl_ms, prefill, decoding, kv_fraction):
        if (not math.isfinite(now) or now < 0 or self.last is not None and now < self.last
                or type(running) is not int or type(waiting) is not int or min(running, waiting) < 0
                or type(prefill) is not bool or type(decoding) is not bool
                or kv_fraction is not None and not 0 <= kv_fraction <= 1
                or any(x is not None and not 0 <= x < math.inf for x in (ttft_ms, itl_ms))):
            raise ValueError("invalid inference sample")
        if self.last is not None and now - self.last >= .35:
            self.idle_since = None
            self.idle_samples = self.duty = 0
            self.deadline = now + .15
        self.last = now
        arrival = running > self.running
        self.running = running
        active = bool(running or waiting or prefill or decoding)
        if active:
            self.idle_since = None
            self.idle_samples = 0
        if kv_fraction is not None:
            self.pressure = kv_fraction >= (.87 if self.pressure else .95)
        # Memory pressure is distinct from a short compute hold. Maintain
        # pressure until we actually observe recovery.
        if self.pressure:
            return self._hold(now, "memory", .15, True)
        # A first-token observation and prompt growth often arrive in the
        # same scrape. Account for the breach before the arrival fast path.
        if active and ttft_ms is not None and self.ttft is not None and ttft_ms > self.ttft:
            self.next_probe = max(self.next_probe, now + 2.)
            return self._hold(now, "ttft", .35)
        if waiting or prefill or arrival:
            return self._hold(now, "arrival", .15)
        if not active:
            if self.idle_since is None:
                self.idle_since = now
            self.idle_samples += 1
            if (self.idle_samples < 3 or now - self.idle_since < .35
                    or now < self.deadline):
                return self._hold(now, "idle-check")
            self.hold_since = None
            self.duty = 1000
            return Decision(1000, False, "idle")

        if not running or not decoding or self.itl is None or itl_ms is None or itl_ms <= 0:
            return self._hold(now, "no-headroom-sample")
        load = itl_ms / self.itl
        if load >= 1:
            # Crossing the budget during a probe is evidence against
            # immediately probing the same busy decoder again.
            if self.duty:
                self.next_probe = max(self.next_probe, now + 3.)
            return self._hold(now, "latency", .35)
        if now < self.deadline:
            return self._hold(now, "cooldown")
        if self.duty == 1000:
            self.duty = 0
        # Fast decrease, slower additive increase. The control value is
        # requested wall-time duty for short work items, never an SM partition.
        if load > .965:
            self.duty //= 2
            self.next_probe = max(self.next_probe, now + .15)
        elif load < .94 and now >= self.next_probe:
            step = max(3, round(75 * (1 - load)))
            self.duty = min(999, self.duty + step)
            self.next_probe = now + .12
        if not self.duty:
            return self._hold(now, "latency-margin")
        self.hold_since = None
        return Decision(self.duty, False, "decode")


class Writer:
    """NIF1 uses local atomic replacement. Never replace a foreign file."""
    def __init__(self, path: Path):
        self.path = path
        self.sequence = time.time_ns()
        self.active = False

    @contextmanager
    def owned(self):
        path = self.path
        if self.active or path.is_symlink() or not path.parent.is_dir():
            raise ValueError("use a state path in a private local directory")
        lock = path.with_name(path.name + ".lock")
        if lock.is_symlink():
            raise ValueError("unexpected state lock")
        with lock.open("a+b") as owner:
            if os.name == "nt":
                import msvcrt
                owner.seek(0)
                msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if path.exists():
                if not path.is_file() or path.stat().st_size >= 100:
                    raise ValueError("state file already in use")
                m = re.fullmatch(rb"NIF1 (\d+) (\d+) (\d+) ([01])\n", path.read_bytes())
                if not m:
                    raise ValueError("unrecognized state file")
                ts, seq, duty, trim = map(int, m.groups())
                if not (0 < ts < 2**63 and 0 < seq < 2**63 and duty <= 1000 and not (duty and trim)):
                    raise ValueError("invalid state file")
            self.active = True
            try:
                self.send(Decision(0, True, "start"))
                try:
                    yield self
                finally:
                    self.send(Decision(0, True, "stop"))
            finally:
                self.active = False

    def send(self, decision):
        if not self.active:
            raise RuntimeError("state lock required")
        if (type(decision.permille) is not int or not 0 <= decision.permille <= 1000
                or type(decision.release) is not bool or decision.permille and decision.release):
            raise ValueError("invalid duty or release")
        self.sequence += 1
        data = (f"NIF1 {time.time_ns() // 1_000_000} {self.sequence} "
                f"{decision.permille} {int(decision.release)}\n").encode("ascii")
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".nif-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            for retry in range(5):
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:
                    if retry == 4:
                        raise
                    time.sleep(.002)
        finally:
            Path(tmp).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--engine", choices=("vllm", "sglang"), default="vllm")
    parser.add_argument("--url", default="http://127.0.0.1:8000/metrics")
    parser.add_argument("--token-env", help="name of bearer token environment variable for loopback or HTTPS")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--ttft-ms", type=float)
    parser.add_argument("--itl-ms", type=float)
    parser.add_argument("--interval-ms", type=int, default=80)
    args = parser.parse_args()
    if not 30 <= args.interval_ms <= 150:
        parser.error("interval must be 30..150 ms")
    bearer = None
    if args.token_env is not None:
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", args.token_env):
            parser.error("invalid token environment variable name")
        bearer = os.environ.get(args.token_env)
        if not bearer:
            parser.error("empty metrics token")
    factory = Collector
    if args.engine == "sglang":
        if __package__:
            from .sglang_signals import Collector as factory
        else:
            from sglang_signals import Collector as factory
    policy = Policy(ttft_ms=args.ttft_ms, itl_ms=args.itl_ms)
    collector = factory()
    halted = False

    def stop(*_):
        nonlocal halted
        halted = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    previous = None
    with Writer(args.state).owned() as writer:
        while not halted:
            tick = time.perf_counter()
            try:
                metrics = read_metrics(args.url, .14, allow_remote=args.allow_remote, bearer=bearer)
                sample = collector.observe(metrics)
                action = policy.update(now=time.perf_counter(), **vars(sample))
                if time.perf_counter() - tick >= .2:
                    raise ValueError("sample too old")
            except (ValueError, OSError):
                action = Decision(0, True, "signal-error")
                policy, collector = policy.reset_after_error(), factory()
            if halted:
                break
            writer.send(action)
            if previous != action.reason:
                print(f"{action.reason}  duty={action.permille}/1000  reclaim_hint={int(action.release)}", flush=True)
                previous = action.reason
            time.sleep(max(.005, tick + args.interval_ms / 1000 - time.perf_counter()))


if __name__ == "__main__":
    main()
