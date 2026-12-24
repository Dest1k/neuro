# SPDX-License-Identifier: MIT
"""Specialize the sealed PAIR266 session for B52, then A43. Text only."""
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import mandate259, prepare259, session


# PAIR266 after prepare259 and mandate259, both with after_b50=True.
# Four fields are supplied by the offline builder. Pin everything else,
# including both schedules, retirement, full abort proof and issuance checks.
_SHAPE = {
    "A": "4bd22eb8d67ac1c05f108aba8ce79f95735db8c0685826057d9f13ea045e2f01",
    "B": "a8e52f854ab6a48791c051272923233d4234bb821fac1e1168ea135cb3ba1a16",
}


def _check(source, leg):
    if type(source) is not str or type(leg) is not str or leg not in _SHAPE:
        raise ValueError("expected a sealed session for A or B")
    key = "v81=P("
    path, = (line for line in source.splitlines() if line.startswith(key))
    match = re.fullmatch(r"v81=P\('(/[^'\\]+)'\)", path)
    if not match:
        raise ValueError("expected an absolute kit path")
    folder = PurePosixPath(match[1])
    if (folder.name != leg or ".." in folder.parts or str(folder) != match[1]
            or folder.parent.name == "astra-scale26-pair266"):
        raise ValueError("wrong or spent kit")
    shape = session._once(source, path, key + "#")
    for key in (" origin259=", " assert sha(builder)==",
                " assert bind['leg']=='B' and sha(f/'release/worker25.py')=="):
        line, = (row for row in shape.splitlines() if row.startswith(key))
        if not re.fullmatch("'[0-9a-f]{64}'", line[len(key):]):
            raise ValueError("malformed build or origin pin")
        shape = session._once(shape, line, key + "#")
    session._pin(shape, _SHAPE[leg])


def adapt(source: str, leg: str) -> str:
    """Use B51's verified retirement as origin. Apply package278.session last."""
    _check(source, leg)
    old = mandate259._CONTROL.format(control="PAIR266", result="PAIR261-RESULT1")
    new = mandate259._CONTROL.format(control="PAIR278", result="RENDER276-RESULT1")
    text = session._once(source, old, new)
    text = session._once(text, "known('PAIR261-RESULT1',event)", "known('RENDER276-RESULT1',event)")
    name = "b51" if leg == "B" else "a43"
    target = "b52" if leg == "B" else "a43"
    before = (name, leg, None if leg == "B" else "b51")
    after = (target, leg, None if leg == "B" else "b52")
    text = session._once(text, f"assert (name,leg,ref)=={before!r}", f"assert (name,leg,ref)=={after!r}")
    text = session._once(text, f"def run(name):\n assert name=={name!r}",
                         f"def run(name):\n assert name=={target!r}")
    text = session._once(text, f"def deliver(name):\n assert name=={name!r} and name=='b51'",
                         "def deliver(name):\n " + ("assert name=='b52'" if leg == "B" else
                                                    "raise ValueError('control has no worker')"))
    if leg == "B":
        # B51 also aborted after two known deliveries and two confirmed exits.
        # Keep the entire negative certificate and independent worker return.
        proof = session._once(prepare259._B51,
                              "assert last==p/'b50' and ref is None and name=='b51'",
                              "assert last==p/'b51' and ref is None and name=='b52'")
        text = session._once(text, prepare259._B51, proof)
    else:
        text = session._once(text, prepare259._A43_AFTER_B51, " assert ref=='b52' and name=='a43'\n")
    # B49, B50 and B51 are spent. The existing previous-generation guard
    # additionally covers B52 when A43 follows a successful comparison leg.
    anchor = " assert generation!=get(p/'b50/binding.json')['generation']\n"
    text = session._once(text, anchor, anchor + " assert generation!=get(p/'b51/binding.json')['generation']\n")
    compile(text, "<next278>", "exec", dont_inherit=True)
    return text
