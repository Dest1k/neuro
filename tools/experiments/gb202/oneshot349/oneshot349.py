# SPDX-License-Identifier: MIT
"""One absolute intermediate readiness check within the original window."""
import time

from wake_gate324 import (GateWindow, _enter_window, _finish, _leave_window,
                          _sleep_remaining, _unpack_inspection)


def _controls(stop, revoked):
    if stop():
        return "stop"
    if revoked():
        return "revoked"
    return None


def _full_inspect(inspect, key_of, ready, current, stop, revoked):
    terminal = _controls(stop, revoked)
    if terminal is not None:
        return terminal, None, False
    if not ready():
        raise RuntimeError("ready check failed")
    if not current():
        raise RuntimeError("current check failed")
    is_ready, stalled = _unpack_inspection(inspect())
    terminal = _controls(stop, revoked)
    if terminal is not None:
        return terminal, None, True
    if not current():
        raise RuntimeError("current check failed after inspect")
    return (("ready" if is_ready else "stalled"),
            (None if is_ready else key_of(stalled)), True)


def _snapshot(versions, key):
    snapshot = dict(versions())
    if len(snapshot) != 4 or key not in snapshot:
        raise ValueError("snapshot must cover the stalled rank and all four ranks")
    return snapshot


def _sleep_to(target_ns, clock, sleep_fn):
    remaining_ns = target_ns - clock()
    if remaining_ns > 0:
        sleep_fn(remaining_ns / 1e9)


def run_one(window, inspect, versions, read_version, key_of, *, checkpoint_ns,
            mode="full", ready, current, stop, revoked,
            clock=time.perf_counter_ns, sleep_fn=time.sleep):
    owner = _enter_window(window)
    if owner is None:
        return dict(status="busy", error="window-busy", inspections=0, probes=0,
                    rank_reads=0, checkpoint_done=False)
    inspections = 0
    probes = 0
    checkpoint_done = False

    def result(status, error=None):
        return dict(status=status, error=error, inspections=inspections,
                    probes=probes, rank_reads=4 * inspections + probes,
                    checkpoint_done=checkpoint_done)

    def finish(status):
        _finish(window, (status, None))
        return result(status)

    def after(status, final):
        if status in ("stop", "revoked"):
            return finish(status)
        if clock() > window.deadline_ns:
            return finish("timeout")
        if status == "ready":
            return finish("ready")
        if final:
            return finish("stalled")
        return None

    def full():
        nonlocal inspections
        status, key, performed = _full_inspect(
            inspect, key_of, ready, current, stop, revoked)
        if performed:
            inspections += 1
        return status, key, performed

    try:
        if window._result is not None:
            previous = window._result[0]
            terminal = _controls(stop, revoked)
            if terminal is not None:
                return result(terminal)
            if previous not in ("stop", "revoked", "callback-error"):
                _sleep_remaining(window, clock, sleep_fn)
            return result("spent")
        if mode not in ("full", "probe", "wait"):
            raise ValueError("unknown one-shot mode")
        if (type(checkpoint_ns) is not int
                or not 0 <= checkpoint_ns <= window.deadline_ns):
            raise ValueError("checkpoint must be inside the original window")

        status, key, _performed = full()
        final = after(status, clock() >= window.deadline_ns)
        if final is not None:
            return final

        if mode == "wait":
            terminal = _controls(stop, revoked)
            if terminal is not None:
                return finish(terminal)
            _sleep_to(window.deadline_ns, clock, sleep_fn)
            status, _key, _performed = full()
            return after(status, True)

        if clock() < checkpoint_ns:
            _sleep_to(checkpoint_ns, clock, sleep_fn)
        if clock() == checkpoint_ns:
            if mode == "full":
                status, _key, checkpoint_done = full()
                final = after(status, clock() >= window.deadline_ns)
                if final is not None:
                    return final
            else:
                terminal = _controls(stop, revoked)
                if terminal is not None:
                    return finish(terminal)
                snapshot = _snapshot(versions, key)
                current_version = read_version(key)
                probes += 1
                checkpoint_done = True
                terminal = _controls(stop, revoked)
                if terminal is not None:
                    return finish(terminal)
                if clock() > window.deadline_ns:
                    return finish("timeout")
                if current_version != snapshot[key]:
                    status, _key, _performed = full()
                    final = after(status, clock() >= window.deadline_ns)
                    if final is not None:
                        return final
                elif clock() >= window.deadline_ns:
                    return finish("stalled")

        terminal = _controls(stop, revoked)
        if terminal is not None:
            return finish(terminal)
        if clock() > window.deadline_ns:
            return finish("timeout")
        _sleep_to(window.deadline_ns, clock, sleep_fn)
        status, _key, _performed = full()
        return after(status, True)
    except BaseException as error:
        if window._result is None:
            _finish(window, ("callback-error", type(error).__name__))
        raise
    finally:
        _leave_window(window, owner)
