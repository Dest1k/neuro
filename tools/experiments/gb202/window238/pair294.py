# SPDX-License-Identifier: MIT
"""Fresh B-first comparison of the exact B56 worker with the fixed control."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import delta291, mandate259, reverse285, session

B_SESSION = "8b0ef801a3d6233a3e075f4dc9c7125225458726f8fa8eb28d119b507bb6dccc"
ORIGIN = "03dd36356426fb7f105d20d32583d8489d5f8cd81a213cb7e727a1feb4e35ca6"
PROOF = "51209f17688c24c4f60e80f145a0fcf71faa5a32dc195c138fa113f7655036c2"
CLOSED = "3a2da5ea6d84ec59f596539f64f901f3cf74939f9ecbc97d89253468fdb5425c"


def adapt(source, leg, kit, builder_sha):
    target = PurePosixPath(kit)
    if (leg not in ("A", "B") or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-pair294" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    first = leg == "B"
    session._pin(source, B_SESSION if first else reverse285.SOURCES["A"])
    once = session._once
    old = target.parent / ("astra-scale26-delta291" if first else "astra-scale26-pair283") / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    grant, result = ("DELTA291", "PROBE288-RESULT1") if first else ("PAIR283", "PAIR278-RESULT1")
    s = once(s, control.format(control=grant, result=result),
             control.format(control="PAIR294", result="DELTA291-RESULT1"))
    s = once(s, f"known('{result}',event)", "known('DELTA291-RESULT1',event)")
    before, after = (("b56","B",None), ("b57","B",None)) if first else (
        ("a44","A","b53"), ("a46","A","b57"))
    s = once(s, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    for method in (("run", "deliver") if first else ("run",)):
        head = f"def {method}(name):\n assert name=="
        s = once(s, head + repr(before[0]), head + repr(after[0]))
    if first:
        s = once(s, "assert last==p/'b55' and ref is None and name=='b56'",
                 "assert last==p/'b56' and ref is None and name=='b57'")
        s = once(s, delta291.ORIGIN, ORIGIN)
        s = once(s, "5e38cb03f0140eb77df8beb5aec3c526ac374652d58d229b726b72178a462ecb", PROOF)
        s = once(s, "dfc4c65fec32971c7af7d914c4a372017dd37e1eaa665f27f803a68a37fe24a5", CLOSED)
        s = once(s, "5670cbf33ecee64dc5066ead4d561c8a80ddcfe814df553c90b5e8c7a37ae133", builder_sha)
        if s.count(delta291.WORKER) != 1:
            raise ValueError("worker changed")
        anchor = " assert generation!=get(p/'b55/binding.json')['generation']\n"
        more = ["b56"]
    else:
        s = once(s, "e13cdc7ffc198055936857bd26a6ab88ea815645ee910831457f4786186b73c9", ORIGIN)
        s = once(s, "assert ref=='b53' and name=='a44'", "assert ref=='b57' and name=='a46'")
        s = once(s, " assert aa['leg']=='B'\n",
                 " assert aa['leg']=='B' and aa['confirmed_exits']==2 and not aa['delivery_unknown']\n")
        start = s.index(" intent=last/'retire/slot.intent.json'", s.index("def prepare(name,leg,ref=None):"))
        s = s[:start] + reverse285._RETURN + s[s.index(" restored=get(last/'preserved/restored.json')", start):]
        s = once(s, "9673e7dd0ff99611f47c1e1514a55769c9230592a27bf2d956ff1f4643a770a8", builder_sha)
        anchor = " assert generation!=get(p/'a43/binding.json')['generation']\n"
        more = ["b53", "a44", "a45", "b54", "b55", "b56"]
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n" for name in more))
    compile(s, "<pair294>", "exec", dont_inherit=True)
    return s
