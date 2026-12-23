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
import threading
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


_MS = 1_000_000  # All policy clocks and durations below are integer nanoseconds.


class Policy:
    """Aim for measured latency headroom. Unknown headroom means no probe."""

    def __init__(self, *, ttft_ms=None, itl_ms=None):
        for limit in (ttft_ms, itl_ms):
            if limit is not None and not 0 < limit < math.inf:
                raise ValueError("latency limits must be positive finite milliseconds")
        self.ttft, self.itl = ttft_ms, itl_ms
        self.last_ns = self.idle_since_ns = self.hold_since_ns = None
        self.deadline_ns = self.next_probe_ns = 0
        self.duty = self.running = self.idle_samples = 0
        self.pressure = False

    def reset_after_error(self):
        new = Policy(ttft_ms=self.ttft, itl_ms=self.itl)
        new.pressure = self.pressure
        new.next_probe_ns = self.next_probe_ns
        return new

    def _hold(self, now, reason, delay=0, release=False):
        self.deadline_ns = max(self.deadline_ns, now + delay)
        self.duty = 0
        if self.hold_since_ns is None:
            self.hold_since_ns = now
        return Decision(0, release or now - self.hold_since_ns > 3000 * _MS, reason)

    def update(self, *, now, **sample):
        """Compatibility entry point for callers that supply seconds."""
        if not math.isfinite(now) or now < 0:
            raise ValueError("invalid inference sample")
        return self.update_ns(now=round(now * 1_000_000_000), **sample)

    def update_ns(self, *, now, running, waiting, ttft_ms, itl_ms, prefill, decoding, kv_fraction,
                  payload_ready=False, confirmed_idle=False):
        """Use the original monotonic clock; confirmed_idle skips only duplicate continuity."""
        if (type(payload_ready) is not bool or type(confirmed_idle) is not bool
                or type(now) is not int or now < 0
                or self.last_ns is not None and now < self.last_ns
                or type(running) is not int or type(waiting) is not int or min(running, waiting) < 0
                or type(prefill) is not bool or type(decoding) is not bool
                or kv_fraction is not None and not 0 <= kv_fraction <= 1
                or any(x is not None and not 0 <= x < math.inf for x in (ttft_ms, itl_ms))):
            raise ValueError("invalid inference sample")
        if self.last_ns is not None and now - self.last_ns >= 350 * _MS:
            self.idle_since_ns = None
            self.idle_samples = self.duty = 0
            self.deadline_ns = now + 150 * _MS
        self.last_ns = now
        arrival = running > self.running
        self.running = running
        active = bool(running or waiting or prefill or decoding)
        if active:
            self.idle_since_ns = None
            self.idle_samples = 0
        # Do not lose the probe penalty when the same sample also carries
        # queue or memory pressure.
        if (active and self.duty and self.itl is not None and itl_ms is not None
                and itl_ms >= self.itl):
            self.next_probe_ns = max(self.next_probe_ns, now + 3000 * _MS)
        if kv_fraction is not None:
            self.pressure = kv_fraction >= (.87 if self.pressure else .95)
        # Memory pressure is distinct from a short compute hold. Maintain
        # pressure until we actually observe recovery.
        if self.pressure:
            self.idle_since_ns = None
            self.idle_samples = 0
            return self._hold(now, "memory", 150 * _MS, True)
        # A first-token observation and prompt growth often arrive in the
        # same scrape. Account for the breach before the arrival fast path.
        if active and ttft_ms is not None and self.ttft is not None and ttft_ms > self.ttft:
            self.next_probe_ns = max(self.next_probe_ns, now + 2000 * _MS)
            return self._hold(now, "ttft", 350 * _MS)
        if waiting or prefill or arrival:
            return self._hold(now, "arrival", 150 * _MS)
        if not active:
            if self.idle_since_ns is None:
                self.idle_since_ns = now
            self.idle_samples += 1
            if ((not confirmed_idle and (self.idle_samples < 3 or now - self.idle_since_ns < 350 * _MS))
                    or now < self.deadline_ns):
                return self._hold(now, "idle-check")
            self.hold_since_ns = None
            self.duty = 1000
            return Decision(1000, False, "idle")

        if not payload_ready or not running or not decoding or self.itl is None or itl_ms is None or itl_ms <= 0:
            return self._hold(now, "no-headroom-sample")
        load = itl_ms / self.itl
        if load >= 1:
            return self._hold(now, "latency", 350 * _MS)
        if now < self.deadline_ns:
            return self._hold(now, "cooldown")
        if self.duty == 1000:
            self.duty = 0
        # Fast decrease, slower additive increase. The control value is
        # requested wall-time duty for short work items, never an SM partition.
        if load > .965:
            self.duty //= 2
            self.next_probe_ns = max(self.next_probe_ns, now + 150 * _MS)
        elif load < .94 and now >= self.next_probe_ns:
            step = max(3, round(75 * (1 - load)))
            self.duty = min(999, self.duty + step)
            self.next_probe_ns = now + 120 * _MS
        if not self.duty:
            return self._hold(now, "latency-margin")
        self.hold_since_ns = None
        return Decision(self.duty, False, "decode")


@dataclass(frozen=True, eq=False)
class Request:
    """Identity is local to this arbiter. A retry gets a fresh handle."""
    epoch: int
    index: int
    request_in_ns: int


class RequestGate:
    """Embed at trusted request ingress. A single publisher owns the TP group.

    Call arrive before dispatch, payload at the first meaningful delta and
    end only on confirmed backend completion. On uncertain cancellation call
    disconnected. A lost event source requires a fresh controller. Poll
    observe independently from the ingress thread. Never await GPU drain
    here. On lost output the last NIF1 grant can live until its original TTL.
    """

    def __init__(self, publish, policy, *, decode=False, clock=time.perf_counter_ns):
        if type(decode) is not bool:
            raise ValueError("decode must be explicit")
        self._lock = threading.Lock()
        self._clock = clock
        self._writer = publish if isinstance(publish, Writer) else None
        self._publish = publish
        self._policy = policy
        self._decode = decode
        self._open = set()
        self._pending = set()
        self._uncertain = set()
        self._revision = self._epoch = self._scrape = 0
        self.failed = False

    def _send(self, action, snapshot=None):
        try:
            if self._writer is not None:
                self._writer.send(action, retries=0)
            else:
                self._publish(action, self._epoch, snapshot)
        except Exception:
            # Never retry a failed grant or propagate a telemetry failure
            # through the gateway. A later poll can only publish zero.
            self.failed = True
            return Decision(0, True, "writer-lost")
        return action

    def arrive(self, count=1):
        entered = self._clock()
        if type(count) is not int or count < 1:
            raise ValueError("empty arrival")
        with self._lock:
            self._epoch += 1
            self._revision += 1
            group = tuple(Request(self._epoch, i, entered) for i in range(count))
            self._open.update(group)
            self._pending.update(group)
            self._policy = self._policy.reset_after_error()
            self._send(Decision(0, self._policy.pressure, "request"))
            return group

    def payload(self, ticket):
        with self._lock:
            if ticket in self._pending and ticket not in self._uncertain:
                self._pending.remove(ticket)
                self._revision += 1

    def disconnected(self, ticket):
        with self._lock:
            if ticket in self._open and ticket not in self._uncertain:
                self._uncertain.add(ticket)
                self._pending.add(ticket)
                self._revision += 1
                self._policy = self._policy.reset_after_error()
                self._send(Decision(0, self._policy.pressure, "unconfirmed"))

    def end(self, ticket):
        with self._lock:
            if ticket in self._open:
                self._pending.discard(ticket)
                self._uncertain.discard(ticket)
                self._open.remove(ticket)
                self._revision += 1
                # Even a partial end changes the decode cohort and invalidates
                # every positive grant based on the previous population.
                if self._policy.duty:
                    self._send(Decision(0, self._policy.pressure, "request-end"))
                self._policy = self._policy.reset_after_error()

    def _checked_group(self, tickets):
        """Caller holds the publication lock."""
        if type(tickets) not in (tuple, list):
            raise ValueError("tickets must be a tuple or list")
        tickets = tuple(tickets)
        if not 1 <= len(tickets) <= 8 or any(type(t) is not Request for t in tickets):
            raise ValueError("expected 1..8 request handles")
        handles = set(tickets)
        if len(handles) != len(tickets):
            raise ValueError("duplicate tickets")
        if self.failed or self._uncertain or self._policy.duty:
            raise ValueError("group is not safely held")
        if handles != self._open:
            raise ValueError("incomplete or foreign ticket group")
        return handles

    def check_group(self, tickets):
        """Check the current HOLD without changing demand or publishing.

        The single publisher must serialize this snapshot with the body write.
        """
        with self._lock:
            self._checked_group(tickets)

    def end_group(self, tickets):
        """Close a complete isolated group after verified delivery and idle.

        All requests must still be held. This publishes nothing. A separate
        fresh observation remains necessary before a positive grant.
        """

        with self._lock:
            handles = self._checked_group(tickets)
            policy = self._policy.reset_after_error()
            self._open.clear()
            self._pending.clear()
            self._revision += len(handles)
            self._policy = policy

    def lost(self):
        with self._lock:
            self.failed = True
            self._revision += 1
            self._send(Decision(0, True, "source-lost"))

    def observe(self, read, *, raise_on_error=False, confirmed_idle=False):
        """Never hold the publication lock over I/O; confirmed_idle follows verified delivery+idle."""
        if type(confirmed_idle) is not bool:
            raise ValueError("confirmed idle must be explicit")
        with self._lock:
            self._scrape += 1
            version = self._revision, self._scrape
            started = self._clock()
            was_active = self._policy.duty > 0
        try:
            snap = read()
        except Exception:
            if raise_on_error:
                self.lost()
                raise
            snap = None
        with self._lock:
            if version[1] != self._scrape:
                return Decision(0, False, "superseded")
            now = self._clock()
            if self.failed:
                return self._send(Decision(0, True, "source-lost"))
            try:
                if snap is None or not 0 <= now - started < 200_000_000:
                    raise ValueError("invalid or late observation")
                fields = vars(snap).copy()
                if version[0] != self._revision:
                    # An older sample may tighten limits, never clear pressure
                    # or grant a probe to a different cohort.
                    p = self._policy
                    kv, ttft, itl = fields["kv_fraction"], fields["ttft_ms"], fields["itl_ms"]
                    if ttft is not None and p.ttft is not None and ttft > p.ttft:
                        p.next_probe_ns = max(p.next_probe_ns, now + 2000 * _MS)
                    if was_active and itl is not None and p.itl is not None and itl >= p.itl:
                        p.next_probe_ns = max(p.next_probe_ns, now + 3000 * _MS)
                    if kv is not None and kv >= .95:
                        p.pressure = True
                        return self._send(Decision(0, True, "memory"))
                    return Decision(0, False, "superseded")
                if self._open and (self._pending or not self._decode
                                   or len(self._open) != fields["running"]):
                    fields["waiting"] = max(1, fields["waiting"])
                ready = bool(self._decode and self._open and not self._pending
                             and len(self._open) == fields["running"])
                trusted_idle = confirmed_idle and not (self._open or self._pending or self._uncertain)
                action = self._policy.update_ns(now=now, payload_ready=ready,
                                                confirmed_idle=trusted_idle, **fields)
            except (TypeError, KeyError, ValueError, OverflowError):
                self._policy = self._policy.reset_after_error()
                if raise_on_error:
                    self.failed = True
                    self._send(Decision(0, True, "signal-error"))
                    raise
                return self._send(Decision(0, True, "signal-error"))
            if not action.permille or self._writer is None:
                return self._send(action, snap)
        # Prepare grants outside the revocation lock. Only the atomic
        # rename or single nonblocking pipe write is serialized with ingress.
        try:
            with self._writer.prepare(action) as commit:
                # A reader can temporarily block a Windows replacement. Only
                # grants may retry. Revalidate *after* each unlocked delay.
                for retry in range(5):
                    if retry:
                        time.sleep(.002)
                    with self._lock:
                        if self.failed or version != (self._revision, self._scrape):
                            return Decision(0, False, "superseded")
                        if not 0 <= self._clock() - started < 200_000_000:
                            self._policy = self._policy.reset_after_error()
                            return self._send(Decision(0, True, "signal-error"))
                        try:
                            commit(0)
                        except PermissionError:
                            if retry == 4 or not self._writer.active:
                                raise
                            continue
                        return action
        except Exception:
            self.lost()
            return Decision(0, True, "writer-lost")


if os.name == "nt":
    import ctypes as _ct
    from ctypes import wintypes as _w

    class _RenameInfo(_ct.Structure):
        _fields_ = [("flags", _w.DWORD), ("root", _w.HANDLE), ("length", _w.DWORD),
                    ("name", _w.WCHAR * 1)]

    _k32 = _ct.WinDLL("kernel32", use_last_error=True)
    _create = _k32.CreateFileW
    _create.argtypes = [_w.LPCWSTR, _w.DWORD, _w.DWORD, _w.LPVOID, _w.DWORD, _w.DWORD, _w.HANDLE]
    _create.restype = _w.HANDLE
    _set_info = _k32.SetFileInformationByHandle
    _set_info.argtypes = [_w.HANDLE, _ct.c_int, _w.LPVOID, _w.DWORD]
    _set_info.restype = _w.BOOL
    _close = _k32.CloseHandle
    _close.argtypes = [_w.HANDLE]
    _close.restype = _w.BOOL

    def _replace_with_readers(tmp, destination):
        # Same-directory, private NIF1 files only. FileRenameInfoEx with
        # REPLACE_IF_EXISTS | POSIX_SEMANTICS keeps old readers on the old
        # file. The next reader sees the new frame without a delete gap.
        name = os.path.abspath(destination).encode("utf-16-le")
        buf = _ct.create_string_buffer(_ct.sizeof(_RenameInfo) + len(name))
        info = _RenameInfo.from_buffer(buf)
        info.flags, info.length = 3, len(name)
        _ct.memmove(_ct.addressof(buf) + _RenameInfo.name.offset, name, len(name))
        # DELETE access, share read/write/delete, OPEN_EXISTING.
        handle = _create(tmp, 0x10000, 7, None, 3, 0, None)
        if handle == _w.HANDLE(-1).value:
            raise _ct.WinError(_ct.get_last_error())
        try:
            if not _set_info(handle, 22, buf, _ct.sizeof(buf)):
                raise _ct.WinError(_ct.get_last_error())
        finally:
            _close(handle)


def _replace_frame(tmp, path):
    try:
        os.replace(tmp, path)
    except PermissionError as exc:
        if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32):
            raise
        _replace_with_readers(tmp, path)


def _nif1_frame(decision, seq, stamp_ms):
    if (type(decision.permille) is not int or not 0 <= decision.permille <= 1000
            or type(decision.release) is not bool or decision.permille and decision.release):
        raise ValueError("invalid duty or release")
    if not 0 < seq < 2**63 or not 0 < stamp_ms < 2**63:
        raise ValueError("NIF1 sequence or timestamp outside signed int64")
    return f"NIF1 {stamp_ms} {seq} {decision.permille} {int(decision.release)}\n".encode("ascii")


class Writer:
    """NIF1 uses local atomic replacement. Never replace a foreign file."""
    def __init__(self, path: Path):
        self.path = path
        self.sequence = time.time_ns()
        self.active = False
        self._positive = None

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

    def send(self, decision, *, retries=4):
        try:
            with self.prepare(decision) as commit:
                return commit(retries)
        except OSError:
            # If we cannot replace a live grant, remove only our exact last
            # positive frame in this private, single-writer directory.
            if self.active and self._positive is not None:
                try:
                    if (not self.path.is_symlink() and self.path.is_file()
                            and self.path.stat().st_size == len(self._positive)
                            and self.path.read_bytes() == self._positive):
                        self.path.unlink()
                        self._positive = None
                except OSError:
                    pass  # The worker's original expiry still applies.
            raise

    @contextmanager
    def prepare(self, decision):
        if not self.active:
            raise RuntimeError("state lock required")
        seq = self.sequence + 1
        data = _nif1_frame(decision, seq, time.time_ns() // 1_000_000)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".nif-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)

            def commit(retries):
                if not self.active or seq != self.sequence + 1:
                    raise RuntimeError("superseded control frame")
                for retry in range(retries + 1):
                    try:
                        _replace_frame(tmp, self.path)
                        self.sequence = seq
                        self._positive = data if decision.permille else None
                        return seq
                    except PermissionError:
                        if retry == retries:
                            raise
                        time.sleep(.002)
            yield commit
        finally:
            Path(tmp).unlink(missing_ok=True)


class InferencePipe(Writer):
    """Single-use NIF1 transport to exactly one child on stdin.

    Enter owned(), pass reader to Popen, then call child_started() immediately
    after Popen succeeds. Closing the writer signals EOF (fail closed), even
    if the last queued frame was a grant. Do not send a final frame on exit:
    the child may already have exited normally. A failed send is terminal.
    """

    def __init__(self):
        self.sequence = 0
        self.active = self._used = False
        self._reader = self._writer = None
        self._lock = threading.RLock()

    def _shutdown(self):
        # Caller holds _lock. Detach first so a delayed commit or context
        # exit cannot close a descriptor subsequently reused by the OS.
        self.active = False
        reader, writer = self._reader, self._writer
        self._reader = self._writer = None
        try:
            if writer is not None:
                os.close(writer)
        finally:
            if reader is not None:
                os.close(reader)

    @contextmanager
    def owned(self):
        with self._lock:
            if self._used:
                raise RuntimeError("inference pipe is single-use")
            self._used = True
            try:
                self._reader, self._writer = os.pipe()
                if os.name == "nt":
                    import msvcrt
                    msvcrt.setmode(self._writer, os.O_BINARY)
                os.set_blocking(self._writer, False)
                self.active = True
                self.send(Decision(0, True, "start"))
            except BaseException:
                self._shutdown()
                raise
        try:
            yield self
        finally:
            with self._lock:
                self._shutdown()

    @property
    def reader(self):
        with self._lock:
            if self._reader is None:
                raise RuntimeError("no pipe reader available for handoff")
            return self._reader

    def child_started(self):
        with self._lock:
            reader = self.reader
            self._reader = None
            try:
                os.close(reader)
            except BaseException:
                self._shutdown()
                raise

    def send(self, decision, *, retries=0):
        with self._lock, self.prepare(decision) as commit:
            return commit(retries)

    @contextmanager
    def prepare(self, decision):
        with self._lock:
            if not self.active:
                raise RuntimeError("inference pipe is not active")
            try:
                seq = self.sequence + 1
                prepared = time.monotonic_ns()
                stamp = time.time_ns() // 1_000_000
                data = _nif1_frame(decision, seq, stamp)
            except BaseException:
                self._shutdown()
                raise
            pending = True

        def commit(retries, *, before_write=None):
            # RequestGate rechecks the cohort before commit. Neither a stale
            # prepared grant nor an escaped callback may consume a sequence.
            with self._lock:
                if not pending or not self.active or seq != self.sequence + 1:
                    raise RuntimeError("superseded control frame")
                try:
                    if (not 0 <= time.monotonic_ns() - prepared < 350_000_000
                            or not 0 <= time.time_ns() // 1_000_000 - stamp < 350):
                        raise TimeoutError("expired NIF1 frame")
                    # The bounded int64 fields keep this below 100 bytes.
                    # Never retry, even after a short write or EAGAIN.
                    if before_write is not None and before_write() is not True:
                        raise RuntimeError("group grant withdrawn")
                    if os.write(self._writer, data) != len(data):
                        raise OSError("incomplete NIF1 pipe write")
                    self.sequence = seq
                    return seq
                except BaseException:
                    self._shutdown()
                    raise

        try:
            yield commit
        finally:
            with self._lock:
                pending = False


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
    if args.itl_ms is not None:
        print("Metrics-only controller holds during decode. Request events required for probes.",
              file=sys.stderr)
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
            tick = time.perf_counter_ns()
            try:
                metrics = read_metrics(args.url, .14, allow_remote=args.allow_remote, bearer=bearer)
                sample = collector.observe(metrics)
                action = policy.update_ns(now=time.perf_counter_ns(), **vars(sample))
                if time.perf_counter_ns() - tick >= 200 * _MS:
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
            remaining_ns = tick + args.interval_ms * _MS - time.perf_counter_ns()
            time.sleep(max(5 * _MS, remaining_ns) / 1_000_000_000)


if __name__ == "__main__":
    main()
