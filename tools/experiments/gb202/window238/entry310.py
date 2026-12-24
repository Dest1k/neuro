# SPDX-License-Identifier: MIT
"""Bind a new AB comparison to the closed B61. Only A50 supplies the prior expiry."""
from inspect import getsource
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import clock306, interval304, mandate259, session


SESSIONS = {"A": "a6b1e712068c61bed1eb7d17486dc8e92579af8f33a45d8ded59027de8c79fcf",
            "B": "5b2b490f16556fa086d428c4596b8e26fcc1f0b97f2d01082fdc3be6784adeaf"}
BUILDERS = {"A": "9002e5a0b3589b0d95b49e2b92afa8ca363c376aa13b32266e7d0930918f8839",
            "B": "d67b1035d1200a7c35415339b3d5088aa0b75d3b2b1ca24f327fb8e7ec12b978"}
ORIGIN = "e3642255fb5b05b9c235477c475d8cd2baa3fbeb5d831c4d25ad5a15960b73ca"
CLOSED = "1d670d851353d086702c7612ced7acb192be6e634dcde4210ce2409bc39aa226"


def selector():
    """Reuse the verified no-window path without accepting a chain of missing baselines."""
    s = getsource(interval304._interval_source304)
    for old, new in (("_interval_source304", "_interval_source310"),
                     ("A49", "A50"), ("B60", "B61"), ('"a49"', '"a50"'), ('"b60"', '"b61"'),
                     ("aec30bf20756e9646e1b896e4b56e8e15cb6b3cba8419d2c09d6dd41eef498e2", CLOSED)):
        s = session._once(s, old, new)
    return s


def adapt(source, leg, kit, builder_sha):
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-entry310" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-clock306" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="CLOCK306", result="REVERSE304-RESULT1"),
             control.format(control="ENTRY310", result="CLOCK306-RESULT1"))
    s = once(s, "known('REVERSE304-RESULT1',event)", "known('CLOCK306-RESULT1',event)")
    s = once(s, clock306.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    s = s.replace("'a50'", "'a51'")
    if leg == "A":
        s = once(s, "assert last==p/'b60' and ref is None", "assert last==p/'b61' and ref is None")
        s = once(s, getsource(interval304._interval_source304), selector())
        s = once(s, "last = _interval_source304(last, cfg)", "last = _interval_source310(last, cfg)")
    else:
        s = s.replace("'b61'", "'b62'")
    anchor = " assert generation!=get(p/'b60/binding.json')['generation']\n"
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
        for name in ("a50", "b61")))
    compile(s, "<session310>", "exec", dont_inherit=True)
    return s
