# SPDX-License-Identifier: MIT
"""Counterbalance PAIR294 using fresh operations and the same measured code."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import delta291, mandate259, reverse285, session

SESSIONS = {
    "A": "e6829cd6f9622dd4789768413c98e355ddc0b2dba7fda6a65b50032538919ba6",
    "B": "42d75b487a2e9a38eab36d79817f205e2896a6e05bad2fab7eedeb28d71b663b",
}
BUILDERS = {
    "A": "be92eb25c940c9482d42cc457ff071bc8ba9e1020e840014d5fc10465b9cb22b",
    "B": "d6516c320b0ee2ffaeb08498985efa0609a48be5ee264a814d15f20127c8f432",
}
ORIGIN = "4ceca029626ee8949852dfcca9a89736276613df2d385d9f121aad77e536499f"
PROOF = "d7b4face9a1a0f29da28666a411ae919c65868d56494a2384f1919257998144a"


def adapt(source, leg, kit, builder_sha):
    """Keep A46 as the origin only. B58 must use the new A47 proof."""
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-reverse297" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-pair285" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR285", result="PAIR283-RESULT1"),
             control.format(control="REVERSE297", result="PAIR294-RESULT1"))
    s = once(s, "known('PAIR283-RESULT1',event)", "known('PAIR294-RESULT1',event)")
    s = once(s, reverse285.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    if leg == "A":
        before, after = ("a45", "A", None), ("a47", "A", None)
        control = reverse285._CONTROL
        updated = control.replace("'a44'", "'a46'").replace("'a45'", "'a47'").replace("'b53'", "'b57'")
        # Replace only the explicitly pinned proof, independently of leg labels.
        updated = once(updated, "bb7a143db500a31dbd3b256fc9e3be21eb8a8999e24c662e7480e5fd1a450705", PROOF)
        s = once(s, control, updated)
    else:
        before, after = ("b54", "B", "a45"), ("b58", "B", "a47")
        s = once(s, reverse285._WORKER,
                 reverse285._WORKER.replace("a45", "a47").replace("b54", "b58"))
        s = once(s, "6bac7c87f67f6b24a6e9922fa8688b46b567df898b833bad015a8e1f3123ed97", delta291.WORKER)
    s = once(s, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    for method in (("run",) if leg == "A" else ("run", "deliver")):
        head = f"def {method}(name):\n assert name=="
        s = once(s, head + repr(before[0]), head + repr(after[0]))
    anchor = " assert generation!=get(p/'a44/binding.json')['generation']\n"
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
        for name in ("a45", "b54", "b55", "b56", "b57", "a46")))
    compile(s, "<reverse297>", "exec", dont_inherit=True)
    return s
