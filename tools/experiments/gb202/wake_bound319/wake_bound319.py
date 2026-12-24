# SPDX-License-Identifier: MIT
"""One bounded early wake per absolute window, with safe polling fallback."""
from dataclasses import dataclass, field
import os
import select
import struct
import time

SLEEP_NS = 5_000_000
IN_Q_OVERFLOW = 0x00004000
_EVENT_HEADER = struct.Struct("=iIII")


class _WakeFailure(Exception):
    pass


@dataclass
class WakeWindow:
    deadline_ns: int
    _result: object = field(default=None, init=False, repr=False)

    @property
    def exited(self):
        return self._result == ("notified", None)


def _finish(window, result):
    window._result = result
    return result


def _sleep_remaining(window, clock, sleep_fn):
    remaining_ns = max(0, window.deadline_ns - clock())
    if remaining_ns > 0:
        sleep_fn(remaining_ns / 1e9)


def _fallback(window, error, clock, sleep_fn):
    result = _finish(window, ("fallback", error))
    _sleep_remaining(window, clock, sleep_fn)
    return result


def _validate_events(raw):
    if not raw:
        raise _WakeFailure("empty-read")
    offset = 0
    while offset < len(raw):
        if len(raw) - offset < _EVENT_HEADER.size:
            raise _WakeFailure("malformed-event")
        _wd, mask, _cookie, name_size = _EVENT_HEADER.unpack_from(raw, offset)
        offset += _EVENT_HEADER.size
        if offset + name_size > len(raw):
            raise _WakeFailure("malformed-event")
        if mask & IN_Q_OVERFLOW:
            raise _WakeFailure("queue-overflow")
        offset += name_size


def wake_wait(observer, key, window, *, clock=time.perf_counter_ns,
              select_fn=select.select, read_fn=os.read, sleep_fn=time.sleep):
    if window._result is not None:
        if window.exited:
            return "exited", None
        return window._result
    if window.deadline_ns - clock() <= 0:
        return _finish(window, ("timeout", None))
    try:
        fd = next((fd for fd, (name, _stream) in observer.tails.items()
                   if name == key), None)
        if fd is None:
            return _fallback(window, "missing-rank", clock, sleep_fn)
        ready = select_fn([fd], [], [],
                          max(0, window.deadline_ns - clock()) / 1e9)[0]
        if fd not in ready:
            result = _finish(window, ("timeout", None))
            _sleep_remaining(window, clock, sleep_fn)
            return result
        if window.deadline_ns - clock() <= 0:
            return _finish(window, ("timeout", None))
        _validate_events(read_fn(fd, 65536))
        if window.deadline_ns - clock() <= 0:
            return _finish(window, ("timeout", None))
    except _WakeFailure as error:
        return _fallback(window, str(error), clock, sleep_fn)
    except (OSError, ValueError) as error:
        return _fallback(window, type(error).__name__, clock, sleep_fn)
    return _finish(window, ("notified", None))


def inspect_ranks(paths, edge, prior, complete, *, parse, advance, read):
    paths = tuple(paths)
    if len(paths) != 4 or len(set(paths)) != 4:
        raise ValueError("invalid progress ranks")
    stalled = None
    for path in paths:
        raw = read(path)
        complete[path] = raw.endswith(b"\n")
        state = advance(parse, prior.get(path), raw, edge)
        prior[path] = state
        if (state[4] < 2 or not complete[path]) and stalled is None:
            stalled = path
    return stalled is None, stalled, complete


def _check_pass(rank_ready, ready, current, stop, revoked):
    ready_ok = ready()
    current_ok = current()
    stopped = stop()
    is_revoked = revoked()
    if stopped:
        return "stop"
    if is_revoked:
        return "revoked"
    if not ready_ok:
        raise RuntimeError("ready check failed")
    if not current_ok:
        raise RuntimeError("bridge check failed")
    return "ready" if rank_ready() else "stalled"


def run_window(window, observer, key, rank_ready, *, ready, current, stop,
               revoked, clock=time.perf_counter_ns, select_fn=select.select,
               read_fn=os.read, sleep_fn=time.sleep):
    passes = [_check_pass(rank_ready, ready, current, stop, revoked)]
    result = dict(status=passes[-1], wake="unused", error=None, passes=passes)
    if result["status"] != "stalled":
        return result
    if window.exited:
        _sleep_remaining(window, clock, sleep_fn)
        return result
    selected_key = key() if callable(key) else key
    result["wake"], result["error"] = wake_wait(
        observer, selected_key, window, clock=clock, select_fn=select_fn,
        read_fn=read_fn, sleep_fn=sleep_fn)
    if result["wake"] == "notified":
        passes.append(_check_pass(rank_ready, ready, current, stop, revoked))
        result["status"] = passes[-1]
        if result["status"] == "stalled":
            _sleep_remaining(window, clock, sleep_fn)
    return result
