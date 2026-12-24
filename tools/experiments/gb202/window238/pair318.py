# SPDX-License-Identifier: MIT
"""Rebind a fresh AB comparison after A51. Never issue or run an operation."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import entry310, interval312, mandate259, session


SESSIONS = {"A": "a25f9415633f1dba6913b40d0e92f6a0f01036aca36a1ea13b45515420d5e79c",
            "B": "d3426a0317d3b4d6f9375f71dbfc038b3d765a13d05af75ea889d1ad79a1fe09"}
BUILDERS = {"A": "c5f4a596444ce53767853f745e819d1fbb5866f42fd0569ff5dfdd2aaac39347",
            "B": "3fad4eb062a35a2cdc03ff91fd451c3fce09f1a9c169e2cd1f0f2a4605f35cb3"}
ORIGIN = "10ee624fa9a1bab489b2ab8964b000c863513d45a6a6f2b1070a00df794d42ef"


def adapt(source, leg, kit, builder_sha):
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-pair318" or not re.fullmatch("[0-9a-f]{64}", builder_sha)
            or builder_sha in BUILDERS.values()):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    s = interval312.adapt(source) if leg == "A" else source
    once = session._once
    old = target.parent / "astra-scale26-entry310" / leg
    s = once(s, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="ENTRY310", result="CLOCK306-RESULT1"),
             control.format(control="PAIR318", result="PAIRGAP317-RESULT1"))
    s = once(s, "known('CLOCK306-RESULT1',event)", "known('PAIRGAP317-RESULT1',event)")
    s = once(s, entry310.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    # Change only operation literals. Historical filenames remain intact.
    if s.count("'a51'") != (3 if leg == "A" else 2) or s.count("'b62'") != (0 if leg == "A" else 4):
        raise ValueError("unexpected operation references")
    s = s.replace("'a51'", "'a52'").replace("'b62'", "'b63'")
    if leg == "A":
        s = once(s, "assert last==p/'b61' and ref is None", "assert last==p/'a51' and ref is None")
    anchor = " assert generation!=get(p/'b61/binding.json')['generation']\n"
    s = once(s, anchor, anchor + anchor.replace("b61/", "a51/"))
    compile(s, "<session318>", "exec", dont_inherit=True)
    return s
