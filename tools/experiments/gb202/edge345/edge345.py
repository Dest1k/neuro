# SPDX-License-Identifier: MIT
"""Bounded stale-notification reconciliation for a dedicated progress observer."""
import os
import select
import time

from wake_gate324 import (_GateFailure, GateWindow, _check_pass, _enter_window,
                          _finish, _leave_window, _sleep_remaining,
                          _validate_modify_events)

MAX_EVENTS = 4


def _controls(stop, revoked):
    if stop():
        return "stop"
    if revoked():
        return "revoked"
    return None


def _notification(observer, key, window, clock, select_fn, read_fn):
    try:
        claim_method = getattr(observer, "claim", None)
        if not callable(claim_method):
            return "fallback", "claim-unavailable"
        if getattr(observer, "pending", False) or getattr(observer, "ready", False):
            return "fallback", "observer-busy"
        claim = claim_method(key)
        if claim is None:
            return "fallback", "observer-busy"
        with claim as lease:
            if lease is None or lease.key != key:
                return "fallback", "wrong-lease"
            if getattr(observer, "pending", False) or getattr(observer, "ready", False):
                return "fallback", "observer-busy"
            remaining_ns = max(0, window.deadline_ns - clock())
            if remaining_ns <= 0:
                return "timeout", None
            ready = select_fn([lease.fd], [], [], remaining_ns / 1e9)[0]
            if lease.fd not in ready:
                return "timeout", None
            if window.deadline_ns - clock() <= 0:
                return "timeout", None
            _validate_modify_events(read_fn(lease.fd, 65536))
            if window.deadline_ns - clock() <= 0:
                return "timeout", None
            return "event", None
    except KeyError:
        return "fallback", "missing-rank"
    except _GateFailure as error:
        return "fallback", str(error)
    except (OSError, ValueError) as error:
        return "fallback", type(error).__name__


def _snapshot(versions, key):
    snapshot = dict(versions())
    if len(snapshot) != 4 or key not in snapshot:
        raise ValueError("snapshot must cover the stalled rank and all four ranks")
    return snapshot


def run_edge(window, observer, inspect, versions, read_version, key_of, *,
             ready, current, stop, revoked,
             clock=time.perf_counter_ns, select_fn=select.select,
             read_fn=os.read, sleep_fn=time.sleep):
    owner = _enter_window(window)
    if owner is None:
        return dict(status="busy", error="window-busy", events=0,
                    inspections=0, probes=0)
    events = 0
    inspections = 0
    probes = 0

    def result(status, error=None):
        return dict(status=status, error=error, events=events,
                    inspections=inspections, probes=probes)

    def expired():
        return clock() >= window.deadline_ns

    try:
        if window._result is not None:
            previous = window._result[0]
            terminal = _controls(stop, revoked)
            if terminal is not None:
                return result(terminal)
            if previous not in ("stop", "revoked", "callback-error"):
                _sleep_remaining(window, clock, sleep_fn)
            return result("spent")
        terminal = _controls(stop, revoked)
        if terminal is not None:
            _finish(window, (terminal, None))
            return result(terminal)
        if expired():
            _finish(window, ("timeout", None))
            return result("timeout")
        observer.prepare()
        terminal = _controls(stop, revoked)
        if terminal is not None:
            _finish(window, (terminal, None))
            return result(terminal)
        if expired():
            _finish(window, ("timeout", None))
            return result("timeout")

        def after_inspection(status):
            if status in ("stop", "revoked"):
                _finish(window, (status, None))
                return result(status)
            if status == "ready":
                final = "timeout" if expired() else "ready"
                _finish(window, (final, None))
                return result(final)
            if expired():
                _finish(window, ("timeout", None))
                return result("timeout")
            return None

        status, key = _check_pass(inspect, key_of, ready, current, stop, revoked)
        inspections += 1
        final = after_inspection(status)
        if final is not None:
            return final
        snapshot = _snapshot(versions, key)

        while True:
            terminal = _controls(stop, revoked)
            if terminal is not None:
                _finish(window, (terminal, None))
                return result(terminal)
            if expired():
                _finish(window, ("timeout", None))
                return result("timeout")
            if events >= MAX_EVENTS:
                _finish(window, ("fallback", "reconcile-budget"))
                _sleep_remaining(window, clock, sleep_fn)
                return result("fallback", "reconcile-budget")

            notification, error = _notification(
                observer, key, window, clock, select_fn, read_fn)
            terminal = _controls(stop, revoked)
            if terminal is not None:
                _finish(window, (terminal, None))
                return result(terminal)
            if notification != "event":
                _finish(window, (notification, error))
                _sleep_remaining(window, clock, sleep_fn)
                return result(notification, error)
            events += 1
            if expired():
                _finish(window, ("timeout", None))
                return result("timeout")

            current_version = read_version(key)
            probes += 1
            terminal = _controls(stop, revoked)
            if terminal is not None:
                _finish(window, (terminal, None))
                return result(terminal)
            if expired():
                _finish(window, ("timeout", None))
                return result("timeout")
            if current_version == snapshot[key]:
                continue

            status, key = _check_pass(inspect, key_of, ready, current, stop, revoked)
            inspections += 1
            final = after_inspection(status)
            if final is not None:
                return final
            snapshot = _snapshot(versions, key)
    except BaseException as error:
        _finish(window, ("callback-error", type(error).__name__))
        raise
    finally:
        _leave_window(window, owner)
