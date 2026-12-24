# SPDX-License-Identifier: MIT
"""Observe the pre-launch path in both legs. Measurements never grant admission."""
from inspect import getsource
from pathlib import PurePosixPath
import re

from tools.experiments.gb202.window238 import interval304, mandate259, reverse304, session
from tools.experiments.gb202.window238.offcpu import offcpu

STEPS = {"A": "42be706831b79f227594d7b2ad86be8de9000c9ec7e7149dbe2af45f9da30c28",
         "B": "60e0bcc5045cf3dc99d519ec9f9be4b009efcce635f9b1fb063b2ddd0785a155"}
SESSIONS = {"A": "5dc12e26e6a65287b458ca1d4b4877a106c7d075d5bcb0ec7514d4fae565b4f1",
            "B": "feeee572ff06fdf60bb49eb6d2bbc55bcd0b2420a711dba3dfcc58fedd9ea57e"}
BUILDERS = {"A": "ceb5d12ef2ebc63c6d0074eca967f448084c160ca5bb8d3bb81523edc93c6f99",
            "B": "78a5290ba067d44b7114700de2fc088a304065081fef1f9c07fae75f5e727670"}
ORIGIN = "7f3ee64b1134bb2617064c1acfe7238be8945484ff6c384f48c8893bc0307e81"
PHASES = ("load", "identity_and_load53", "eligibility", "check_open", "services_and_files")


def sample306(clock):
    """Bracket thread CPU in the same guest clock as the readiness check."""
    try:
        boot = clock.clock_gettime_ns
        return (boot(clock.CLOCK_BOOTTIME), clock.thread_time_ns(), boot(clock.CLOCK_BOOTTIME))
    except (AttributeError, OSError, ValueError, OverflowError):
        return None


def steps(source, leg):
    """Store the six samples in the existing record, before the final age check."""
    session._pin(source, STEPS[leg])
    once = session._once
    first = "\ng=load()\nassert g['ident28']"
    s = once(source, first, "\n" + getsource(sample306) + """
if step=='launch':
    clock306=[sample306(time)]
g=load()
if step=='launch':
    clock306.append(sample306(time))
assert g['ident28']""")
    mark = "    if step=='launch':\n        clock306.append(sample306(time))\n"
    s = once(s, "    g['load53']()\n    assert g['prop']",
             "    g['load53']()\n" + mark + "    assert g['prop']")
    gate = "    gate=g['check_open'](history)\n    assert len(history)>1"
    s = once(s, gate, mark + "    gate=g['check_open'](history)\n" + mark + "    assert len(history)>1")
    rec = "    g['rec'](step+'-bound',history=history,"
    s = once(s, rec, mark + rec)
    s = once(s, "else {'issue_end252':stamp+", "else {'clock306':clock306,'issue_end252':stamp+")
    compile(s, "<steps306>", "exec", dont_inherit=True)
    return s


def analyze(ready, record):
    """Return separate bounds for each phase. No extrapolation beyond the samples."""
    samples = record["clock306"]
    if (type(samples) is not list or len(samples) != len(PHASES)+1
            or any(type(row) is not list for row in samples)):
        raise ValueError("incomplete clock observations")
    rows = tuple(map(tuple, samples))
    bounds = offcpu(rows)
    start, gate, saved = ready["at"], record["history"][-1]["at"], record["t"][1]
    if (not all(type(v) is int and 0 < v < 2**63 for v in (start, gate, saved))
            or ready["gate"] != record["history"][0]
            or not start <= rows[0][0] <= rows[3][2] <= gate <= rows[4][0] <= rows[-1][2] <= saved):
        raise ValueError("unrelated clock observations")
    return dict(to_first_sample_ns=rows[0][0]-start, to_record_ns=saved-start,
                off_cpu_ns=dict(zip(PHASES, bounds, strict=True)),
                thread_ns={k: b[1]-a[1] for k, a, b in zip(PHASES, rows[:-1], rows[1:], strict=True)})


def adapt(source, leg, kit, builder_sha):
    """Fresh A50 followed by B61. B60 remains spent and supplied no interval."""
    target = PurePosixPath(kit)
    if (leg not in SESSIONS or not target.is_absolute() or ".." in target.parts
            or target.name != "astra-scale26-clock306" or not re.fullmatch("[0-9a-f]{64}", builder_sha)):
        raise ValueError("unexpected build or kit")
    session._pin(source, SESSIONS[leg])
    once = session._once
    old = target.parent / "astra-scale26-reverse304" / leg
    s = once(source, f"v81=P({str(old)!r})", f"v81=P({str(target / leg)!r})")
    control = mandate259._CONTROL
    s = once(s, control.format(control="REVERSE304", result="POLL301-RESULT1"),
             control.format(control="CLOCK306", result="REVERSE304-RESULT1"))
    s = once(s, "known('POLL301-RESULT1',event)", "known('REVERSE304-RESULT1',event)")
    s = once(s, reverse304.ORIGIN, ORIGIN)
    s = once(s, BUILDERS[leg], builder_sha)
    s = s.replace("'a49'", "'a50'")
    if leg == "A":
        begin = s.index(" assert last==p/'a48' and ref is None and name=='a50'\n")
        end = s.index(" intent=last/'retire/slot.intent.json'\n", begin)
        s = s[:begin] + """ assert last==p/'b60' and ref is None and name=='a50'
 assert get(last/'closed.json')['no_window'] is True
""" + s[end:]
        s = once(s, " fresh=cfg_new(last)\n previous=verified=restored=pair_proof=None",
                 " fresh=cfg_new(last)\n _prior281(last,fresh)\n previous=verified=restored=pair_proof=None")
        s = interval304.adapt(s)
    else:
        s = s.replace("'b60'", "'b61'")
    anchor = " assert generation!=get(p/'a48/binding.json')['generation']\n"
    s = once(s, anchor, anchor + "".join(
        f" assert generation!=get(p/'{name}/binding.json')['generation']\n"
        for name in ("a49", "b60")))
    compile(s, "<session306>", "exec", dont_inherit=True)
    return s
