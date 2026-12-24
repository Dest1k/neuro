# SPDX-License-Identifier: MIT
"""Adapt the RECONCILE379 caller for a known, uncredited change in history.

Input is source text for an unissued build plus the exact archived observation.
Return source text only. Never edit, load or run an operation here.
"""
import hashlib
import json

OBSERVATION = "418a13e757f3afdf2e0f0bda307effbbaaf9978ddeac1503f384d7fddc5db45c"
JOIN = "9ab6d05b34b1cdcd7b7b28b172364c4cd680bbe5e754fcbbf315ab7c72eceaaa"


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected RECONCILE379 caller")
    return source.replace(old, new, 1)


def integrate(source, archived):
    """Preserve the old floor and its key. Never reuse that key at the barrier."""
    if hashlib.sha256(archived).hexdigest() != OBSERVATION:
        raise ValueError("different observation needs its own reconciliation")
    prior = json.loads(archived)["data"]["after"]
    # Bind this transition to the reviewed transport, engine and commit checks.
    start = source.index('"""Collect aggregates for one bracketed check.')
    end = source.index("    return phase,checked,dict(assessment=proof", start)
    end = source.index("\n", end) + 1
    if hashlib.sha256(source[start:end].encode()).hexdigest() != JOIN:
        raise ValueError("unrecognized reconciliation body")
    # The stage loader does not have the witness module on its path until
    # load53 has verified and loaded the release dependencies.
    source = _once(source, "from gateway_witness3 import check\nfrom threading import Lock as _Lock379",
                   "from threading import Lock as _Lock379")
    source = _once(source, "def open379(sample,pid,generation):",
                   "def open379(sample,pid,generation):\n    from gateway_witness3 import check")
    # This first check only permits observation. Both ends of the subsequent
    # bracket must still match the exact same process, revision and unknown.
    helper = f'''
def history390(row):
    floor=expected['floor']
    prior=open379({prior!r},expected['PROXY'],expected['APPGEN'])
    require379((floor['unknown'],prior['unknown'])==(3,4))
    change=continuity379(floor,prior)
    require379(change.pop('unknown_matches') is False and all(change.values()))
    require379(all(continuity379(prior,row).values()))
    return prior

'''
    source = _once(source, "def check_open(history):", helper + "def check_open(history):")
    source = _once(source, """floor=expected['floor'],reconciled=expected['reconciled'],public=False)
    forward(history[-1],row)""", """floor=expected['floor'],reconciled=expected['reconciled'],public=True)
    history390(row)
    forward(history[-1],row)""")
    source = _once(source, """    require379(all(origin[k]==floor[k] for k in ('revision','unknown')))""",
                   """    prior390=history390(origin)""")
    source = _once(source, "    key=tuple(proof['key'])",
                   """    proof['history_unknown']=[floor['unknown'],prior390['unknown']]
    key=tuple(proof['key'])""")
    _once(source, """        check_open(history)
        rec('intent')
        ch,checked_guard,observation379=enter379(history,frozen)
        forward(history[-1],ch.last)""", "")
    compile(source, "<unissued>", "exec", dont_inherit=True)
    return source
