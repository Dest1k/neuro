# SPDX-License-Identifier: MIT
"""Counterbalance POLL301 with fresh A49 and B60, retaining the measured worker."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import delta291, mandate259, poll301, reverse297, session

SESSIONS = {
    "A": "24ba845f9d6a35ccfc2debd840f211ad88800e002d893bd2ec3d1eab1b5c4735",
    "B": "e98b457d48ff830cbaf145a7085f2287ed5d8d820e9042514d144cad92b1c60f",
}
BUILDERS = {
    "A": "5b30ea199b7b0e602ffab7c9d01deae5a0638a9dcd1cae09b300b0e54f16fa0a",
    "B": "cb4e03c886a35bd2a28954cec463d19731fe0baf0ec177720849ca4d97dd99c7",
}
ORIGIN = "5972b6432b5d2c75160ce41daeb10ad3fc7a6271e566d1f28ef92366c618fad5"
PROOF = "b9cd4859e0abff31c56878498ca4fbd93249b637ade2afd9b33ffeda0e7f01ca"


def adapt(source, leg, kit, builder_sha):
    """Use A48 to reconstruct the origin. Require new A49 evidence for B60."""
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-reverse304" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-reverse297" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="REVERSE297", result="PAIR294-RESULT1"),
             control.format(control="REVERSE304", result="POLL301-RESULT1"))
    s = once(s, "known('PAIR294-RESULT1',event)", "known('POLL301-RESULT1',event)")
    s = once(s, reverse297.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    # Match exact labels. Preserve all prior generation exclusions and file pins.
    s = s.replace("'a47'", "'a49'")
    if leg == "A":
        s = once(s, reverse297.PROOF, PROOF)
        s = once(s, "last==p/'a46'", "last==p/'a48'")
        s = once(s, "prior['pair_ref']=='b57'", "prior['pair_ref']=='b59'")
        s = once(s, "p/'b57')", "p/'b59')")
    else:
        s = s.replace("'b58'", "'b60'")
        s = once(s, delta291.WORKER, poll301.WORKER)
    anchor = " assert generation!=get(p/'a46/binding.json')['generation']\n"
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
        for name in ("a47", "b58", "b59", "a48")))
    compile(s, "<reverse304>", "exec", dont_inherit=True)
    return s
