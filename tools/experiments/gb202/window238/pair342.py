# SPDX-License-Identifier: MIT
"""In-memory SELECT336 templates only. No issuance, staging or operation."""
import ast
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import mandate259, pair329, select336, session

BASE = "a4852fe7f06001a258cafdf25c290dc79ef667205f5558d579885b92bbcb267b"
SESSIONS = {"A": "aa268985dc2c8db682fecc7b6d7d1e3f3199e08d9387473e1a1629e5078e30f1",
            "B": "b95a397f64de4dcd98110ca6e4ba5963f20ef7d095f3219da58a5d9da2aeca4a"}
BUILDERS = {"A": "0d7ebf31da789e4e41b9d082f1137c5fe0004b7e969799ad2b30c3e270f3d2e1",
            "B": "38d3d3c7d0c279fd2bf48d0068e5bb67aacb1858a39ac6a42350dc930d4088b8"}
ORIGIN = "4006a192cabb223ea3237124a92e5e1f32c511ddbc257cf4a7f6e93743ce81ce"
PROOF = "e9688590fa43dda1ae7ae570d3027d77965f0540bd0182c2193e2a76db22a518"
FIRST = "a22ec3bb1659d98fe50812b10c0576fbba9dfcea6dc24b9d36420f31621891b5"
CLOSED = "0deab136b86206720772a7bd3f5bf7d31a5ce0b155e33002d5e32f4d5505ce48"
WORKER = "e902bd7575c64ba440111959e41feff68c1cbd9f5d7dbd4180e9b1a40232ae7d"


def builder(source, leg, fresh, reader):
    """Only B changes its worker. Both legs require verified new provenance."""
    session._pin(source, BUILDERS[leg])
    def literal(name):
        value, = (ast.literal_eval(n.value) for n in ast.parse(source).body
                  if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', None) == name)
        return value

    old = literal("ORIGIN259")
    if type(fresh) is not dict or set(fresh) != set(old) or old == fresh:
        raise ValueError("need the verified new origin")
    source = session._once(source, f"ORIGIN259={old!r}\n", f"ORIGIN259={fresh!r}\n")
    if leg == "B":
        files = literal("FILES259")
        filename = "release/worker25.py"
        patch = select336.worker(files[filename], reader)
        session._pin(patch, WORKER)
        updated = {**files, filename: patch}
        source = session._once(source, f"FILES259={files!r}\n", f"FILES259={updated!r}\n")
    compile(source, "<offline builder342>", "exec", dont_inherit=True)
    return source


def adapt(source, leg, kit, builder_sha):
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-pair342" or not re.fullmatch("[0-9a-f]{64}", builder_sha)
            or builder_sha in BUILDERS.values()):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-pair329" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="PAIR329", result="MATCH328-RESULT1"),
             control.format(control="PAIR342", result="FIT340-RESULT1"))
    s = once(s, "known('MATCH328-RESULT1',event)", "known('FIT340-RESULT1',event)")
    s = once(s, pair329.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    if s.count("'a53'") != (3 if leg == "A" else 2) or s.count("'b64'") != (0 if leg == "A" else 4):
        raise ValueError("unexpected operation references")
    s = s.replace("'a53'", "'a54'").replace("'b64'", "'b65'")
    if leg == "A":
        # Anchor the first interval on B64 after its verified return.
        s = once(s, "assert last==p/'b63' and ref is None", "assert last==p/'b64' and ref is None")
        s = once(s, "prior['pair_ref']=='a52'", "prior['pair_ref']=='a53'")
        s = once(s, "p/'a52')", "p/'a53')")
        for old_pin, new in ((pair329.PROOF, PROOF), (pair329.FIRST, FIRST), (pair329.CLOSED, CLOSED)):
            s = once(s, old_pin, new)
    else:
        s = once(s, pair329.WORKER, WORKER)
    anchor = " assert generation!=get(p/'b63/binding.json')['generation']\n"
    s = once(s, anchor, anchor + anchor.replace("b63/", "a53/") + anchor.replace("b63/", "b64/"))
    compile(s, "<session342>", "exec", dont_inherit=True)
    return s
