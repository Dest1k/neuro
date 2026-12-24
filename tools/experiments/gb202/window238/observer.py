# SPDX-License-Identifier: MIT
"""Retarget the observer side of one sealed A42/B48 window in memory."""

from collections.abc import Mapping
from hashlib import sha256
from types import SimpleNamespace


_CONTROL = "controller.py"
_STEPS = "release/steps.inc"
_READBACK = "release/readback.py"
_REPLY = "release/responder52.py"
_SOURCES = {
    _CONTROL: (
        "5c649bbbc965e7f06c61c6c2cdae1cb2b85f5ae8f758f0cdbf80b2982894d207",
        "f404c7b50be0b44fac2010a5c726e03486b0115d4870d8b616ded13e887c58eb",
    ),
    _STEPS: ("cdb966c20cc3a8b84dfa2d52989494fb955fa157733cf2ff7f07f06e3a6142d6",),
    _READBACK: ("4be968ae5c864d48f21e4594c1c4cd2b29b051299a81ba4e451c191d7b9a7dca",),
    _REPLY: ("ee18200737cae625288ec6fc837cce989b91febc8331d8dc0e71e5c5e29ff2eb",),
}


def _seconds(timing):
    fields = ("total_s", "lease_s", "drain_s", "report_s",
              "observe_s", "calendar_s", "prepare_s")
    values = {name: getattr(timing, name, None) for name in fields}
    if not all(type(v) is int and v > 0 for v in values.values()):
        raise ValueError("positive whole seconds required")
    t = SimpleNamespace(**values)
    if not (t.drain_s < t.lease_s <= t.total_s <= t.calendar_s
            and t.report_s < t.observe_s <= t.total_s):
        raise ValueError("inconsistent observation deadlines")
    return t


def _changes(t):
    # Calendar conflicts use guest microseconds. Preparation is added separately.
    # Preserve the shorter freshness checks for individual preparation stages.
    minutes = r"([1-9]|[1-5][0-9])"
    units = r"(?:([1-9][0-9]*)d)?(?:([1-9]|1[0-9]|2[0-3])h)?(?:" + minutes + "m)?"
    return {
        _CONTROL: (
            ("lease[0] <= 125_000_000_000", f"lease[0] <= {t.lease_s * 10**9}"),
            ("idle < lease[0] + 55 *", f"idle < lease[0] + {t.drain_s} *"),
            ("<300*NS", f"<{t.total_s}*NS"),
            ("['max_drain_gap']<55*NS", f"['max_drain_gap']<{t.drain_s}*NS"),
            ("<265*NS", f"<{t.report_s}*NS"),
            ("preparation_us + 310_000_000", f"preparation_us + {t.calendar_s * 10**6}"),
            ("PREPARATION_US = 105_000_000", f"PREPARATION_US = {t.prepare_s * 10**6}"),
            ("< AGE_LIMIT_S[step] *", f"< min(AGE_LIMIT_S[step], {t.prepare_s}) *"),
        ),
        _STEPS: (
            ("limit=stamp+290*", f"limit=stamp+{t.observe_s}*"),
            # poll accepts signed-int milliseconds. Recompute the remainder
            # after each chunk without renewing the absolute deadline.
            ("if not poll.poll(max(0,(limit-g['bt']()+999999)//1000000)):break",
             "if not poll.poll(min(2147483647,max(0,(limit-g['bt']()+999999)//1000000))):continue"),
        ),
        _READBACK: (
            (r"(?:([12])m)?", units),
            ("minutes, seconds, ms = map", "days, hours, minutes, seconds, ms = map"),
            ("(minutes * 60 + seconds)", "(((days * 24 + hours) * 60 + minutes) * 60 + seconds)"),
            ("([1-9][0-9]{{0,5}})ms", "([1-9][0-9]*)ms"),
            ("int(m[2]) <= 125000", f"int(m[2]) <= {t.lease_s * 1000}"),
            ("min_remaining_ms <= 125000", f"min_remaining_ms <= {t.lease_s * 1000}"),
            ("timeout ([0-9ms]+)", "timeout ([0-9dhms]+)"),
            ("expires ([0-9ms]+)", "expires ([0-9dhms]+)"),
        ),
        _REPLY: (
            ("1 <= seconds <= 125:", f"1 <= seconds <= {t.lease_s}:"),
            ("MAX = 125 * NS", f"MAX = {t.lease_s} * NS"),
        ),
    }


def adapt(files, timing):
    """Return new texts. The assembler binds final hashes after all adapters.

    The caller owns the operation schedule, independent timer and return reserve.
    These four files certify a single fixed interval in the selected variant.
    """
    if not isinstance(files, Mapping):
        raise ValueError("expected source mapping")
    out = dict(files)
    edits = _changes(_seconds(timing))
    for name, pins in _SOURCES.items():
        src = out.get(name)
        if type(src) is not str or sha256(src.encode()).hexdigest() not in pins:
            raise ValueError("unexpected observer source " + name)
        if any(src.count(old) != 1 for old, _ in edits[name]):
            raise ValueError("missing or ambiguous observer anchor " + name)
    for name, changes in edits.items():
        # Resolve all positions on the original. A new duration can itself
        # equal a different old constant (e.g. report_s = 300).
        src = out[name]
        for pos, old, new in sorted(((src.index(old), old, new) for old, new in changes),
                                    reverse=True):
            src = src[:pos] + new + src[pos + len(old):]
        compile(src, "<observer>", "exec", dont_inherit=True)
        out[name] = src
    return out
