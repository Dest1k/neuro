# SPDX-License-Identifier: MIT
"""Conservative client BOOTTIME to boot400-relative MONOTONIC windows."""
from slicetime403 import analyze_lines


def _uint(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name)
    return value


def _offset(pair):
    if not isinstance(pair, dict):
        raise ValueError("clock pair")
    before = _uint(pair.get("boot_before_ns"), "boot_before_ns")
    monotonic = _uint(pair.get("monotonic_ns"), "monotonic_ns")
    after = _uint(pair.get("boot_after_ns"), "boot_after_ns")
    domain = pair.get("domain")
    if before > after:
        raise ValueError("clock pair order")
    if type(domain) is not str or not domain:
        raise ValueError("clock domain")
    return {
        "boot_before_ns": before,
        "boot_after_ns": after,
        "monotonic_ns": monotonic,
        "lower_ns": before - monotonic,
        "upper_ns": after - monotonic,
        "domain": domain,
    }


def _unknown(client_start_ns, client_end_ns, reason, *, outer=None, inner=None):
    return {
        "schema": "align416.v1",
        "status": "unknown",
        "reason": reason,
        "attribution": "unknown",
        "client_window": {"start_ns": client_start_ns, "end_ns": client_end_ns},
        "outer": outer,
        "inner": inner,
    }


def _empty(client_start_ns, client_end_ns, outer):
    return {
        "schema": "align416.v1",
        "status": "empty",
        "attribution": "none",
        "client_window": {"start_ns": client_start_ns, "end_ns": client_end_ns},
        "outer": outer,
        "inner": None,
    }


def align_window(*, client_start_ns, client_end_ns, origin_monotonic_ns,
                 before, after):
    _uint(client_start_ns, "client_start_ns")
    _uint(client_end_ns, "client_end_ns")
    _uint(origin_monotonic_ns, "origin_monotonic_ns")
    if client_start_ns >= client_end_ns:
        raise ValueError("expected a nonempty client window")
    before = _offset(before)
    after = _offset(after)
    if before["upper_ns"] < 0 or after["upper_ns"] < 0:
        return _unknown(client_start_ns, client_end_ns, "offset")
    if before["domain"] != after["domain"]:
        return _unknown(client_start_ns, client_end_ns, "domain")
    if before["monotonic_ns"] > after["monotonic_ns"]:
        return _unknown(client_start_ns, client_end_ns, "order")
    if (before["boot_after_ns"] > client_start_ns
            or after["boot_before_ns"] < client_end_ns):
        return _unknown(client_start_ns, client_end_ns, "bracket")
    if after["upper_ns"] < before["lower_ns"]:
        return _unknown(client_start_ns, client_end_ns, "discontinuity")

    lower = before["lower_ns"]
    upper = after["upper_ns"]
    outer = {
        "start_ns": client_start_ns - upper - origin_monotonic_ns,
        "end_ns": client_end_ns - lower - origin_monotonic_ns,
    }
    inner = {
        "start_ns": client_start_ns - lower - origin_monotonic_ns,
        "end_ns": client_end_ns - upper - origin_monotonic_ns,
    }
    if outer["start_ns"] >= outer["end_ns"] or outer["end_ns"] <= 0:
        return _empty(client_start_ns, client_end_ns, outer)
    if outer["start_ns"] < 0 or inner["start_ns"] < 0 or inner["end_ns"] <= 0:
        return _unknown(client_start_ns, client_end_ns, "outside-capture")
    if inner["start_ns"] >= inner["end_ns"]:
        return _unknown(client_start_ns, client_end_ns, "empty-inner",
                        outer=outer, inner=None)
    return {
        "schema": "align416.v1",
        "status": "bounded",
        "attribution": "bounded-time-only",
        "client_window": {"start_ns": client_start_ns, "end_ns": client_end_ns},
        "offset_bounds_ns": {"lower_ns": lower, "upper_ns": upper},
        "outer": outer,
        "inner": inner,
    }


def analyze_client_window(lines, **kwargs):
    result = align_window(**kwargs)
    if result["status"] != "bounded":
        return result
    records = list(lines)
    result["outer_analysis"] = analyze_lines(
        records, result["outer"]["start_ns"], result["outer"]["end_ns"])
    result["inner_analysis"] = analyze_lines(
        records, result["inner"]["start_ns"], result["inner"]["end_ns"])
    return result
