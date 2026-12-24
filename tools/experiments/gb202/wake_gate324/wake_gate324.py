# SPDX-License-Identifier: MIT
"""Strict caller/observer gate for one owned, bounded inotify wake."""
from dataclasses import dataclass, field
import os
import select
import struct
import time

IN_MODIFY = 0x00000002
IN_UNMOUNT = 0x00002000
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
_SOURCE_LOSS = IN_UNMOUNT | IN_IGNORED
_EVENT_HEADER = struct.Struct("=iIII")


class _GateFailure(Exception):
    pass


@dataclass
class GateWindow:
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


def _validate_modify_events(raw):
    if not raw:
        raise _GateFailure("empty-read")
    offset = 0
    while offset < len(raw):
        if len(raw) - offset < _EVENT_HEADER.size:
            raise _GateFailure("malformed-event")
        _wd, mask, _cookie, name_size = _EVENT_HEADER.unpack_from(raw, offset)
        offset += _EVENT_HEADER.size
        if offset + name_size > len(raw):
            raise _GateFailure("malformed-event")
        if mask & IN_Q_OVERFLOW:
            raise _GateFailure("queue-overflow")
        if mask & _SOURCE_LOSS:
            raise _GateFailure("source-lost")
        if mask != IN_MODIFY:
            raise _GateFailure("unexpected-mask")
        offset += name_size


def _wait_owned(lease, window, clock, select_fn, read_fn):
    remaining_ns = max(0, window.deadline_ns - clock())
    ready = select_fn([lease.fd], [], [], remaining_ns / 1e9)[0]
    if lease.fd not in ready:
        return _finish(window, ("timeout", None))
    if window.deadline_ns - clock() <= 0:
        return _finish(window, ("timeout", None))
    _validate_modify_events(read_fn(lease.fd, 65536))
    if window.deadline_ns - clock() <= 0:
        return _finish(window, ("timeout", None))
    return _finish(window, ("notified", None))


def gate_wait(observer, key, window, *, clock=time.perf_counter_ns,
              select_fn=select.select, read_fn=os.read, sleep_fn=time.sleep):
    if window._result is not None:
        if window.exited:
            return "exited", None
        return window._result
    if window.deadline_ns - clock() <= 0:
        return _finish(window, ("timeout", None))
    try:
        if getattr(observer, "pending", False) or getattr(observer, "ready", False):
            result = _finish(window, ("fallback", "observer-busy"))
        else:
            claim = observer.claim(key)
            if claim is None:
                result = _finish(window, ("fallback", "observer-busy"))
            else:
                with claim as lease:
                    if lease is None or lease.key != key:
                        result = _finish(window, ("fallback", "wrong-lease"))
                    elif (getattr(observer, "pending", False)
                          or getattr(observer, "ready", False)):
                        result = _finish(window, ("fallback", "observer-busy"))
                    else:
                        result = _wait_owned(lease, window, clock, select_fn, read_fn)
    except KeyError:
        result = _finish(window, ("fallback", "missing-rank"))
    except _GateFailure as error:
        result = _finish(window, ("fallback", str(error)))
    except (OSError, ValueError) as error:
        result = _finish(window, ("fallback", type(error).__name__))
    if result[0] in ("fallback", "timeout"):
        _sleep_remaining(window, clock, sleep_fn)
    return result


def _unpack_inspection(inspection):
    if not isinstance(inspection, tuple) or len(inspection) != 3:
        raise TypeError("inspection must return (bool, stalled_path, complete)")
    ready, stalled, complete = inspection
    if type(ready) is not bool or not isinstance(complete, dict):
        raise TypeError("invalid inspection types")
    if len(complete) != 4 or any(type(value) is not bool for value in complete.values()):
        raise ValueError("inspection must cover four LF flags")
    if ready != (stalled is None) or (ready and not all(complete.values())):
        raise ValueError("inconsistent inspection result")
    return ready, stalled


def _check_pass(inspect, key_of, ready, current, stop, revoked):
    ready_ok = ready()
    current_ok = current()
    stopped = stop()
    is_revoked = revoked()
    if stopped:
        return "stop", None
    if is_revoked:
        return "revoked", None
    if not ready_ok:
        raise RuntimeError("ready check failed")
    if not current_ok:
        raise RuntimeError("bridge check failed")
    is_ready, stalled = _unpack_inspection(inspect())
    return ("ready" if is_ready else "stalled"), (None if is_ready else key_of(stalled))


def run_gate(window, observer, inspect, key_of, *, ready, current, stop,
             revoked, clock=time.perf_counter_ns, select_fn=select.select,
             read_fn=os.read, sleep_fn=time.sleep):
    status, key = _check_pass(inspect, key_of, ready, current, stop, revoked)
    passes = [status]
    result = dict(status=status, wake="unused", error=None, passes=passes)
    if status != "stalled":
        return result
    if window.exited:
        _sleep_remaining(window, clock, sleep_fn)
        return result
    result["wake"], result["error"] = gate_wait(
        observer, key, window, clock=clock, select_fn=select_fn,
        read_fn=read_fn, sleep_fn=sleep_fn)
    if result["wake"] == "notified":
        result["status"], _key = _check_pass(
            inspect, key_of, ready, current, stop, revoked)
        passes.append(result["status"])
        if result["status"] == "stalled":
            _sleep_remaining(window, clock, sleep_fn)
    return result
